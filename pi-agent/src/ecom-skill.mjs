import crypto from "node:crypto";
import fs from "node:fs";
import { fileURLToPath } from "node:url";

const DEFAULT_SKILL_PATH = fileURLToPath(
  new URL("../../shared/ecom-agent-skill.md", import.meta.url),
);

export const ECOM_SKILL_PATH = process.env.ECOM_SKILL_PATH || DEFAULT_SKILL_PATH;

function parseFrontmatter(raw) {
  const normalized = String(raw || "").replace(/^\uFEFF/, "").replace(/\r\n/g, "\n");
  if (!normalized.startsWith("---\n")) {
    return { metadata: {}, body: normalized.trim() };
  }
  const end = normalized.indexOf("\n---\n", 4);
  if (end < 0) {
    throw new Error("电商 Agent Skill frontmatter 未闭合");
  }
  const metadata = {};
  for (const line of normalized.slice(4, end).split("\n")) {
    const separator = line.indexOf(":");
    if (separator <= 0) continue;
    const key = line.slice(0, separator).trim();
    const value = line.slice(separator + 1).trim();
    if (key) metadata[key] = value;
  }
  return {
    metadata,
    body: normalized.slice(end + "\n---\n".length).trim(),
  };
}

export function loadEcomSkill() {
  const raw = fs.readFileSync(ECOM_SKILL_PATH, "utf8");
  const { metadata, body } = parseFrontmatter(raw);
  if (!body) {
    throw new Error("电商 Agent Skill 内容为空");
  }
  return {
    path: ECOM_SKILL_PATH,
    version: metadata.version || "",
    sha256: crypto.createHash("sha256").update(raw, "utf8").digest("hex"),
    body,
  };
}

export const ECOM_AGENT_SYSTEM_PROMPT = loadEcomSkill().body;
