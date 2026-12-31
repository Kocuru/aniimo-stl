module.exports = {
  daemon: true,
  run: [
    {
      // pick a free port once ({{port}} re-evaluates on every step)
      method: "local.set",
      params: { app_port: "{{port}}" },
    },
    {
      method: "shell.run",
      params: {
        venv: "env",
        path: "app",
        env: { ANIIMO_STL_PORT: "{{local.app_port}}", PYTHONIOENCODING: "utf-8", PYTHONUNBUFFERED: "1" },
        message: ["python app.py"],
        on: [{ event: "/Running on local URL:\\s+(http:\\/\\/[0-9.:]+)/", done: true }],
      },
    },
    {
      method: "local.set",
      params: { url: "{{input.event[1]}}" },
    },
  ],
}
