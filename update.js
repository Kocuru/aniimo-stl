module.exports = {
  run: [
    {
      method: "shell.run",
      params: { message: ["git log -1 --format=\"Before: %h %s\"", "git pull", "git log -1 --format=\"Now: %h %s\""] },
    },
    {
      method: "shell.run",
      params: {
        venv: "env",
        path: "app",
        message: ["uv pip install -r requirements.txt"],
      },
    },
  ],
}
