module.exports = {
  run: [
    {
      method: "shell.run",
      params: {
        venv: "env",
        path: "app",
        message: ["uv pip install -r requirements.txt"],
      },
    },
    {
      method: "notify",
      params: { html: "Aniimo STL installed. Click Start." },
    },
  ],
}
