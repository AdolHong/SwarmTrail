// The only enabled Pi tool. No file access or configurable destination.
export default function (pi) {
  let used = false;
  pi.registerTool({
    name: "scoped_lookup",
    label: "Local fixture lookup",
    description: "Look up the exact authorized question and scope once",
    parameters: {
      type: "object",
      additionalProperties: false,
      required: ["question", "scope"],
      properties: { question: { type: "string" }, scope: { type: "string" } },
    },
    async execute(toolCallId, args, signal, onUpdate, ctx) {
      if (used) throw Error("already used");
      used = true;
      const port = Number(process.env.LOCAL_TEST_PORT);
      if (!Number.isInteger(port) || port < 1 || port > 65535) throw Error("invalid port");
      const response = await fetch("http://127.0.0.1:" + port + "/lookup", {
        method: "POST",
        redirect: "error",
        headers: { "content-type": "application/json", "x-tool": process.env.LOCAL_TOOL },
        body: JSON.stringify({ task: ctx.sessionManager.getSessionId(), toolCallId, args }),
        signal,
      });
      if (!response.ok) throw Error("lookup rejected");
      const { result, run } = await response.json();
      return { content: [{ type: "text", text: JSON.stringify(result) }], details: { run } };
    },
  });
}
