import { defineConfig } from "@playwright/test";

const baseURL = "http://127.0.0.1:4343";

export default defineConfig({
  testDir: "./e2e",
  use: { baseURL },
  webServer: {
    command: "npm run preview -- --host 127.0.0.1 --port 4343 --ignore-lock",
    url: baseURL,
  },
});
