import assert from "node:assert/strict";
import test from "node:test";

process.env.PI_AGENT_NO_LISTEN = "1";
process.env.PI_GENERATION_POLL_MS = "5";
process.env.PI_AGENT_TOKEN = "test-token";
process.env.PI_TOOL_BRIDGE_TOKEN = "test-token";
process.env.PI_TOOL_BRIDGE_URL = "http://bridge.example.test";

const { generationTool, templateGateError } = await import("../src/server.mjs");

test("generation tools submit asynchronously and poll to a final artifact", async () => {
  let statusCalls = 0;
  globalThis.fetch = async (_url, init) => {
    const body = JSON.parse(String(init.body));
    if (body.tool_name === "generate_image") {
      assert.equal(body.arguments.async, true);
      return new Response(JSON.stringify({
        result: {
          ok: true,
          accepted: true,
          pending: true,
          kind: "standalone",
          job_id: "job-async-1",
          status: "queued",
        },
      }), { status: 200 });
    }
    if (body.tool_name === "generation_status") {
      statusCalls += 1;
      if (statusCalls < 2) {
        return new Response(JSON.stringify({
          result: {
            ok: true,
            pending: true,
            kind: "standalone",
            job_id: "job-async-1",
            status: "running",
          },
        }), { status: 200 });
      }
      return new Response(JSON.stringify({
        result: {
          ok: true,
          pending: false,
          kind: "standalone",
          job_id: "job-async-1",
          status: "succeeded",
          assets: [{ id: "asset-1", url: "/api/image/assets/asset-1/file" }],
          artifact: {
            kind: "standalone",
            job_id: "job-async-1",
            status: "succeeded",
            assets: [{ id: "asset-1", url: "/api/image/assets/asset-1/file" }],
          },
          qa: { status: "passed", score: 92 },
          needs_retry: false,
        },
      }), { status: 200 });
    }
    throw new Error(`unexpected tool ${body.tool_name}`);
  };

  const controller = new AbortController();
  const state = {
    ownerId: 7,
    context: { payload: { references: [] } },
    readTemplateIds: new Set(["hero-image"]),
    artifacts: [],
    pendingGenerations: [],
    abortController: controller,
  };
  const accepted = await generationTool(
    state,
    "generate_image",
    { template_id: "hero-image", prompt: "Clean packshot." },
    controller.signal,
  );
  assert.equal(accepted.details.pending, true);
  assert.equal(state.pendingGenerations.length, 1);

  const final = await state.pendingGenerations.shift();
  assert.equal(final.ok, true);
  assert.equal(final.pending, false);
  assert.equal(final.artifact.job_id, "job-async-1");
  assert.equal(state.artifacts.length, 1);
  assert.equal(state.artifacts[0].assets[0].id, "asset-1");
});

test("template gate still requires template reads for template based generation", () => {
  const state = { readTemplateIds: new Set(), context: { current_slots: [] } };
  assert.match(
    templateGateError(state, "generate_image", { template_id: "hero-image" }),
    /必须先调用 get_template/,
  );
  assert.equal(
    templateGateError(state, "generate_image", { template_id: "ai-dynamic" }),
    "",
  );
});
