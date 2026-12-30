import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { Type } from "typebox";
import {
  AuthStorage,
  DefaultResourceLoader,
  ModelRegistry,
  SessionManager,
  createAgentSession,
  defineTool,
} from "@mariozechner/pi-coding-agent";
import { loadEcomSkill } from "./ecom-skill.mjs";

const PORT = Number(process.env.PI_AGENT_PORT || 8090);
const HOST = (process.env.PI_AGENT_HOST || "0.0.0.0").trim() || "0.0.0.0";
const TOKEN = (process.env.PI_AGENT_TOKEN || "").trim();
const BRIDGE_URL = (process.env.PI_TOOL_BRIDGE_URL || "http://127.0.0.1:8089").replace(/\/$/, "");
const BRIDGE_TOKEN = (process.env.PI_TOOL_BRIDGE_TOKEN || TOKEN).trim();
const BODY_LIMIT = 2 * 1024 * 1024;
const SESSION_IDLE_MS = 30 * 60 * 1000;
const MAX_TURNS = 30;
const GENERATION_POLL_MS = Math.max(5, Number(process.env.PI_GENERATION_POLL_MS || 800));
const sessions = new Map();

process.env.PI_TELEMETRY = "0";
process.env.PI_SKIP_VERSION_CHECK = "1";
process.env.PI_OFFLINE = "1";

const ECOM_SKILL = loadEcomSkill();
const SYSTEM_PROMPT = ECOM_SKILL.body;

function emptyUsage() {
  return { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } };
}

function normalizeUsage(raw) {
  if (!raw || typeof raw !== "object") return {};
  const usage = raw.usage || raw;
  const out = {};
  const total = Number(usage.total_tokens ?? usage.totalTokens ?? 0);
  const prompt = Number(usage.prompt_tokens ?? usage.input ?? 0);
  const completion = Number(usage.completion_tokens ?? usage.output ?? 0);
  if (prompt > 0) out.prompt_tokens = prompt;
  if (completion > 0) out.completion_tokens = completion;
  if (total > 0) out.total_tokens = total;
  const cost = Number(usage.cost_usd ?? usage.cost?.total ?? usage.cost ?? 0);
  if (Number.isFinite(cost) && cost > 0) out.cost_usd = cost;
  return out;
}

function mergeUsage(target, source) {
  for (const [key, value] of Object.entries(normalizeUsage(source))) {
    if (typeof value === "number") target[key] = roundNumber((target[key] || 0) + value);
  }
}

function roundNumber(value) {
  return Number.isFinite(value) ? Math.round(value * 100000000) / 100000000 : 0;
}

function extractText(message) {
  const content = message?.content;
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.filter((item) => item?.type === "text").map((item) => item.text || "").join("");
}

function lastAssistantText(messages) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role === "assistant") {
      const text = extractText(message).trim();
      if (text) return text;
    }
  }
  return "";
}

function traceDetail(name, result, isError) {
  if (isError) return "执行失败";
  const details = result?.details && typeof result.details === "object" ? result.details : {};
  if (details.error) return String(details.error).slice(0, 500);
  if (name === "get_template") {
    const templateName = details.template?.name || details.name;
    if (templateName) return `已读取模板：${templateName}`;
  }
  if (name === "generate_image" && details.job_id) return `图片任务 ${details.job_id} · ${details.status || ""}`;
  if (name === "generate_slot" && details.slot_key) return `槽位 ${details.slot_key} · ${details.status || ""}`;
  return "已完成";
}

function templateGateError(state, name, params) {
  if (name === "generate_image") {
    const templateId = String(params.template_id || "").trim();
    if (templateId === "ai-dynamic") return "";
    if (state.readTemplateIds.size === 0) {
      return "生成图片前必须先调用 get_template 读取匹配的完整模板。";
    }
    if (templateId && !state.readTemplateIds.has(templateId)) {
      return `调用 generate_image 前必须先读取模板 ${templateId}。`;
    }
  }
  if (name !== "generate_slot") return "";
  const slotKey = String(params.slot_key || "").trim();
  const currentSlots = Array.isArray(state.context?.current_slots) ? state.context.current_slots : [];
  const current = currentSlots.find((item) => item && item.slot_key === slotKey) || {};
  const candidate = params.slot && typeof params.slot === "object" ? params.slot : {};
  const templateId = String(candidate.template_id || current.template_id || "").trim();
  if (templateId === "ai-dynamic") {
    const structure = candidate.structure_spec || current.structure_spec;
    if (structure && typeof structure === "object" && Object.keys(structure).length > 0) return "";
    return "动态槽位必须提供完整的 structure_spec。";
  }
  if (!templateId) return "槽位缺少模板 ID，无法读取模板。";
  if (!state.readTemplateIds.has(templateId)) {
    return `生成槽位 ${slotKey || templateId} 前必须先调用 get_template 读取模板 ${templateId}。`;
  }
  return "";
}

function toolEnvelope(result) {
  return {
    content: [{ type: "text", text: JSON.stringify(result) }],
    details: result,
  };
}

async function bridgeRequest(state, name, params, signal) {
  const response = await fetch(`${BRIDGE_URL}/api/image/ecom/pi/tools`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Pi-Agent-Token": BRIDGE_TOKEN,
    },
    body: JSON.stringify({
      owner_id: state.ownerId,
      tool_name: name,
      arguments: params || {},
      context: state.context || {},
    }),
    signal,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.detail || `工具桥接 HTTP ${response.status}`);
  }
  return data.result && typeof data.result === "object"
    ? data.result
    : { ok: false, error: "工具没有返回结果" };
}

function recordBridgeResult(state, name, params, result) {
  if (!result?.ok) return;
  if (name === "get_template") {
    const templateId = String(params.template_id || result.template?.id || "").trim();
    if (templateId) state.readTemplateIds.add(templateId);
    return;
  }
  if (!["generate_image", "generate_slot"].includes(name) || result.pending) return;
  const artifact = result.artifact && typeof result.artifact === "object" ? result.artifact : null;
  if (!artifact) return;
  const kind = name === "generate_image" ? "standalone" : "slot";
  const jobId = result.job_id || artifact.job_id || "";
  const normalized = {
    ...artifact,
    kind,
    project_id: kind === "slot" ? result.project_id || artifact.project_id || "" : "",
    slot_key: kind === "slot" ? result.slot_key || artifact.slot_key || "" : "",
    job_id: jobId,
    status: result.status || artifact.status || "",
    assets: result.assets || artifact.assets || [],
    error: result.error || artifact.error || "",
    ...(Number.isFinite(result.generation_ms) ? { generation_ms: result.generation_ms } : {}),
  };
  if (!state.artifacts.some((item) => item.kind === kind && item.job_id === jobId && item.slot_key === normalized.slot_key)) {
    state.artifacts.push(normalized);
  }
}

function abortError() {
  const error = new Error("生成已取消");
  error.name = "AbortError";
  return error;
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(abortError());
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

async function waitForGeneration(state, name, params, submitted, signal) {
  const kind = name === "generate_image" ? "standalone" : "slot";
  const statusArgs = {
    kind,
    job_id: submitted.job_id || "",
    project_id: submitted.project_id || "",
    slot_key: submitted.slot_key || "",
  };
  const deadline = Date.now() + 6 * 60 * 1000;
  const started = Date.now();
  let lastError = "";
  while (!signal?.aborted && Date.now() < deadline) {
    await wait(GENERATION_POLL_MS, signal);
    let status;
    try {
      status = await bridgeRequest(state, "generation_status", statusArgs, signal);
    } catch (error) {
      if (signal?.aborted || error?.name === "AbortError") throw abortError();
      lastError = error instanceof Error ? error.message : String(error);
      continue;
    }
    if (status.pending) continue;
    status.generation_ms = Math.max(0, Date.now() - started);
    recordBridgeResult(state, name, params, status);
    return status;
  }
  if (signal?.aborted) throw abortError();
  return { ok: false, pending: false, error: lastError ? `图片生成等待超时：${lastError}` : "图片生成等待超时。" };
}

async function generationTool(state, name, params, signal) {
  const gateError = templateGateError(state, name, params || {});
  if (gateError) return toolEnvelope({ ok: false, error: gateError });
  let submitted;
  try {
    submitted = await bridgeRequest(state, name, { ...(params || {}), async: true }, signal);
  } catch (error) {
    return toolEnvelope({ ok: false, error: error instanceof Error ? error.message : String(error) });
  }
  if (!submitted.ok || !submitted.pending) {
    recordBridgeResult(state, name, params || {}, submitted);
    return toolEnvelope(submitted);
  }
  const pendingSignal = state.abortController?.signal || signal;
  const pending = waitForGeneration(state, name, params || {}, submitted, pendingSignal)
    .catch((error) => ({ ok: false, pending: false, error: error instanceof Error ? error.message : String(error) }));
  state.pendingGenerations.push(pending);
  return toolEnvelope(submitted);
}

async function bridgeTool(state, name, params, signal) {
  const gateError = templateGateError(state, name, params || {});
  if (gateError) return toolEnvelope({ ok: false, error: gateError });
  const result = await bridgeRequest(state, name, params || {}, signal);
  recordBridgeResult(state, name, params || {}, result);
  return toolEnvelope(result);
}

function createTools(state) {
  const bridge = (name, params, signal) => bridgeTool(state, name, params, signal);
  return [
    defineTool({
      name: "get_template",
      label: "读取模板",
      description: "按运行上下文模板目录中的 template_id 读取完整电商模板 JSON。写模板化生图 Prompt 或调用生图工具前必须先调用。",
      parameters: Type.Object({
        template_id: Type.String(),
      }),
      executionMode: "sequential",
      execute: async (_toolCallId, params, signal) => bridge("get_template", params, signal),
    }),
    defineTool({
      name: "generate_image",
      label: "生成图片",
      description: "异步提交一张独立电商图片。prompt 必须是通过全部电商规则和模板结构编写的最终完整 Prompt。image_key 传运行上下文中的参考图 id。size 支持 1:1、3:2、2:3、16:9、9:16、4:3、3:4 或像素尺寸，例如 1024x1024、819x1024。工具返回 pending 时只说明正在生成，后台完成后会再次提供真实结果。",
      parameters: Type.Object({
        prompt: Type.String(),
        negative_prompt: Type.Optional(Type.String()),
        template_id: Type.Optional(Type.String()),
        image_key: Type.Optional(Type.String()),
        size: Type.Optional(Type.String()),
        quality: Type.Optional(Type.String()),
        format: Type.Optional(Type.String()),
        visible_text: Type.Optional(Type.Array(Type.String())),
        subject_ratio_pct: Type.Optional(Type.Number()),
        whitespace_pct: Type.Optional(Type.Number()),
        reason: Type.Optional(Type.String()),
      }),
      executionMode: "sequential",
      execute: async (_toolCallId, params, signal) => generationTool(state, "generate_image", params, signal),
    }),
    defineTool({
      name: "generate_slot",
      label: "生成套图槽位",
      description: "异步生成、重做或更新当前套图中的一个槽位。slot_key 必须来自运行上下文的当前方案；修改结构或 Prompt 时必须使用准确 slot_key。工具返回 pending 时只说明正在生成，后台完成后会再次提供真实结果。",
      parameters: Type.Object({
        slot_key: Type.String(),
        slot: Type.Optional(Type.Any()),
        prompt: Type.Optional(Type.String()),
        reason: Type.Optional(Type.String()),
      }),
      executionMode: "sequential",
      execute: async (_toolCallId, params, signal) => generationTool(state, "generate_slot", params, signal),
    }),
    defineTool({
      name: "submit_result",
      label: "提交方案",
      description: "仅在商品资料、视觉风格、转化驱动力或套图槽位发生修改时调用。提交完整更新后的方案字段，未修改的字段保持原样。普通问答和闲聊不要调用。",
      parameters: Type.Object({
        reply: Type.Optional(Type.String()),
        title: Type.Optional(Type.String()),
        package_key: Type.Optional(Type.String()),
        product: Type.Optional(Type.Any()),
        style_lock: Type.Optional(Type.Any()),
        conversion_driver: Type.Optional(Type.String()),
        reference_states: Type.Optional(Type.Array(Type.Any())),
        slots: Type.Optional(Type.Array(Type.Any())),
        reason: Type.Optional(Type.String()),
      }),
      executionMode: "sequential",
      execute: async (_toolCallId, params) => {
        state.submitted = params && typeof params === "object" ? params : {};
        return {
          content: [{ type: "text", text: JSON.stringify({ ok: true }) }],
          details: { ok: true },
        };
      },
    }),
  ];
}

function createModel(config) {
  const provider = String(config.provider || "temubox-openai");
  const model = {
    id: String(config.model || ""),
    name: String(config.model || ""),
    api: String(config.api || "openai-completions"),
    provider,
    baseUrl: String(config.base_url || ""),
    reasoning: Boolean(config.reasoning),
    input: Array.isArray(config.input) ? config.input : ["text"],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: Number(config.context_window || 128000),
    maxTokens: Number(config.max_tokens || 4096),
    headers: config.headers && typeof config.headers === "object" ? config.headers : undefined,
    compat: config.compat || {
      supportsDeveloperRole: false,
      supportsReasoningEffort: false,
      supportsUsageInStreaming: true,
    },
  };
  if (!model.id || !model.baseUrl) throw new Error("Pi Agent 缺少模型或 Base URL");
  return model;
}

function seedHistory(session, history, model) {
  if (!Array.isArray(history) || !history.length) return;
  const messages = history
    .filter((item) => item && ["user", "assistant"].includes(item.role) && typeof item.content === "string")
    .map((item) => item.role === "user"
      ? { role: "user", content: item.content, timestamp: Date.now() }
      : {
          role: "assistant",
          content: [{ type: "text", text: item.content }],
          api: model.api,
          provider: model.provider,
          model: model.id,
          usage: emptyUsage(),
          stopReason: "stop",
          timestamp: Date.now(),
        });
  session.agent.state.messages = messages;
}

async function createSession(sessionId, body) {
  const model = createModel(body.model || {});
  const authStorage = AuthStorage.inMemory();
  authStorage.setRuntimeApiKey(model.provider, String(body.model?.api_key || ""));
  const modelRegistry = ModelRegistry.inMemory(authStorage);
  const workspace = fs.mkdtempSync(path.join(os.tmpdir(), "temubox-pi-workspace-"));
  const agentDir = path.join(workspace, "agent");
  fs.mkdirSync(agentDir, { recursive: true });
  const loader = new DefaultResourceLoader({
    cwd: workspace,
    agentDir,
    systemPromptOverride: () => SYSTEM_PROMPT,
  });
  await loader.reload();
  const state = {
    ownerId: Number(body.owner_id || 0),
    context: body.context || {},
    artifacts: [],
    readTemplateIds: new Set(),
    submitted: null,
    pendingGenerations: [],
    abortController: null,
  };
  const customTools = createTools(state);
  const { session } = await createAgentSession({
    cwd: workspace,
    agentDir,
    model,
    authStorage,
    modelRegistry,
    resourceLoader: loader,
    sessionManager: SessionManager.inMemory(),
    noTools: "builtin",
    tools: customTools.map((tool) => tool.name),
    customTools,
  });
  seedHistory(session, body.history, model);
  const entry = { session, state, workspace, modelKey: `${model.provider}:${model.id}:${model.baseUrl}`, busy: false, lastUsed: Date.now() };
  sessions.set(sessionId, entry);
  return entry;
}

function cleanupSessions() {
  const now = Date.now();
  for (const [sessionId, entry] of sessions) {
    if (!entry.busy && now - entry.lastUsed > SESSION_IDLE_MS) {
      entry.session.dispose();
      fs.rmSync(entry.workspace, { recursive: true, force: true });
      sessions.delete(sessionId);
    }
  }
}

function writeSse(response, event, data) {
  if (response.writableEnded) return;
  response.write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
}

async function readBody(request) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    request.on("data", (chunk) => {
      size += chunk.length;
      if (size > BODY_LIMIT) {
        reject(new Error("请求体过大"));
        request.destroy();
        return;
      }
      chunks.push(chunk);
    });
    request.on("end", () => {
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"));
      } catch {
        reject(new Error("请求体不是有效 JSON"));
      }
    });
    request.on("error", reject);
  });
}

function buildSystemPrompt(body) {
  const parts = [ECOM_SKILL.body.trim()];
  const runtimeContext = String(body.runtime_context || "").trim();
  if (runtimeContext) {
    parts.push(`## 本轮运行上下文\n${runtimeContext}`);
  } else {
    const visionAnalysis = String(body.vision_analysis || "").trim();
    if (visionAnalysis) parts.push(`## 本轮视觉分析\n${visionAnalysis}`);
  }
  return parts.join("\n\n");
}

async function handleRun(request, response) {
  if (!TOKEN) {
    response.writeHead(503, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ error: "PI_AGENT_TOKEN 未配置" }));
    return;
  }
  if ((request.headers["x-pi-agent-token"] || "") !== TOKEN) {
    response.writeHead(401, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ error: "Pi Agent 未授权" }));
    return;
  }
  const body = await readBody(request);
  const expectedSkillHash = String(body.skill_sha256 || "").trim();
  if (expectedSkillHash && expectedSkillHash !== ECOM_SKILL.sha256) {
    response.writeHead(409, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ error: "电商 Agent Skill 版本不一致，请重新构建或重启服务" }));
    return;
  }
  const sessionId = String(body.session_id || `${body.owner_id || 0}:default`);
  const model = createModel(body.model || {});
  const modelKey = `${model.provider}:${model.id}:${model.baseUrl}`;
  let entry = sessions.get(sessionId);
  if (entry && (entry.busy || entry.modelKey !== modelKey)) {
    if (entry.busy) {
      response.writeHead(409, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ error: "该会话正在运行" }));
      return;
    }
    entry.session.dispose();
    fs.rmSync(entry.workspace, { recursive: true, force: true });
    sessions.delete(sessionId);
    entry = null;
  }
  if (!entry) entry = await createSession(sessionId, body);
  entry.busy = true;
  entry.lastUsed = Date.now();
  entry.state.ownerId = Number(body.owner_id || 0);
  entry.state.context = body.context || {};
  entry.state.artifacts = [];
  entry.state.readTemplateIds = new Set();
  entry.state.submitted = null;
  entry.state.pendingGenerations = [];
  const runController = new AbortController();
  entry.state.abortController = runController;
  response.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    Connection: "keep-alive",
    "X-Accel-Buffering": "no",
  });
  let closed = false;
  let finished = false;
  const usage = {};
  const trace = [];
  const toolStarts = new Map();
  let reply = "";
  let turnCount = 0;
  let turnLimitReached = false;
  const started = Date.now();
  const send = (event, data) => writeSse(response, event, data);
  const unsubscribe = entry.session.subscribe((event) => {
    if (closed) return;
    if (event.type === "message_update" && event.assistantMessageEvent?.type === "text_delta") {
      const delta = event.assistantMessageEvent.delta || "";
      reply += delta;
      if (delta) send("text_delta", { delta });
    } else if (event.type === "message_end" && event.message?.role === "assistant") {
      mergeUsage(usage, event.message);
    } else if (event.type === "turn_end") {
      turnCount += 1;
      if (turnCount >= MAX_TURNS && event.message?.stopReason === "toolUse") {
        turnLimitReached = true;
        entry.session.abort().catch(() => undefined);
      }
    } else if (event.type === "tool_execution_start") {
      const start = Date.now();
      toolStarts.set(event.toolCallId, start);
      trace.push({ id: event.toolCallId, name: event.toolName, status: "running", detail: "" });
      send("tool_start", { id: event.toolCallId, name: event.toolName });
    } else if (event.type === "tool_execution_update") {
      send("tool_progress", { id: event.toolCallId, name: event.toolName, detail: "处理中" });
    } else if (event.type === "tool_execution_end") {
      const item = trace.find((row) => row.id === event.toolCallId);
      const businessError = event.result?.details?.ok === false;
      const failed = Boolean(event.isError || businessError);
      if (item) {
        item.status = failed ? "error" : "done";
        item.detail = traceDetail(event.toolName, event.result, failed);
        item.duration_ms = Math.max(0, Date.now() - (toolStarts.get(event.toolCallId) || Date.now()));
      }
      send("tool_end", { id: event.toolCallId, name: event.toolName, isError: failed });
    }
  });
  response.on("close", () => {
    if (finished) return;
    closed = true;
    runController.abort();
    entry.session.abort().catch(() => undefined);
  });
  try {
    const systemPrompt = buildSystemPrompt(body);
    // AgentSession 每次 prompt 会从内部 base prompt 重置 systemPrompt，需同步更新两者。
    entry.session._baseSystemPrompt = systemPrompt;
    entry.session.agent.state.systemPrompt = systemPrompt;
    await entry.session.prompt(String(body.message || "").trim());
    while (!closed && entry.state.pendingGenerations.length) {
      const batch = entry.state.pendingGenerations.splice(0);
      const results = await Promise.all(batch);
      if (closed) return;
      await entry.session.prompt([
        "[后台图片任务结果]",
        JSON.stringify(results),
        "请根据真实结果继续处理。若 qa.status=failed 或 needs_retry=true，修改问题并继续生成。若已完成，直接向用户展示结果并说明关键问题。",
      ].join("\n"));
    }
    if (closed) return;
    if (turnLimitReached) {
      throw new Error(`Agent 已达到 ${MAX_TURNS} 轮上限并停止。`);
    }
    const finalReply = reply.trim() || lastAssistantText(entry.session.messages);
    finished = true;
    send("done", {
      reply: finalReply,
      artifacts: entry.state.artifacts,
      trace,
      usage,
      duration_ms: Math.max(0, Date.now() - started),
      result: entry.state.submitted || {},
    });
  } catch (error) {
    if (!closed) {
      send("error", {
        message: turnLimitReached
          ? `Agent 已达到 ${MAX_TURNS} 轮上限并停止。`
          : error instanceof Error ? error.message : String(error),
      });
    }
  } finally {
    finished = true;
    runController.abort();
    unsubscribe();
    entry.busy = false;
    entry.lastUsed = Date.now();
    if (!response.writableEnded) response.end();
  }
}

const server = http.createServer(async (request, response) => {
  try {
    const url = new URL(request.url || "/", `http://${request.headers.host || "localhost"}`);
    if (request.method === "GET" && url.pathname === "/health") {
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({
        ok: true,
        configured: Boolean(TOKEN),
        package: "@mariozechner/pi-coding-agent/0.73.1",
        node: process.version,
        skill_version: ECOM_SKILL.version,
        skill_sha256: ECOM_SKILL.sha256,
      }));
      return;
    }
    if (request.method === "POST" && url.pathname === "/run") {
      await handleRun(request, response);
      return;
    }
    response.writeHead(404, { "Content-Type": "application/json" });
    response.end(JSON.stringify({ error: "not found" }));
  } catch (error) {
    if (!response.writableEnded) {
      response.writeHead(400, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ error: error instanceof Error ? error.message : String(error) }));
    }
  }
});

setInterval(cleanupSessions, 60_000).unref();
if (process.env.PI_AGENT_NO_LISTEN !== "1") {
  server.listen(PORT, HOST, () => {
    console.log(JSON.stringify({ event: "pi-agent-started", host: HOST, port: PORT, configured: Boolean(TOKEN) }));
  });
}

export {
  bridgeRequest,
  generationTool,
  templateGateError,
  waitForGeneration,
};
