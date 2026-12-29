import { test, expect, type Page, type APIRequestContext } from "@playwright/test";

const SETUP_TOKEN = process.env.WRAITH_SETUP_TOKEN || "";
const PASSWORD = "e2e-password-123";

async function apiJson(response: Awaited<ReturnType<APIRequestContext["post"]>>) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok()) throw new Error(`${response.status()} ${JSON.stringify(body)}`);
  return body;
}

async function login(page: Page, username: string, password: string) {
  await page.goto("/login");
  await page.getByLabel(/username/i).fill(username);
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await page.waitForURL((url) => !url.pathname.startsWith("/login"));
}

test.describe.serial("Wraith browser flows", () => {
  let adminUsername = process.env.WRAITH_E2E_ADMIN_USERNAME || "admin";
  let csrf = "";

  test("first-run setup creates the workspace owner", async ({ page }) => {
    await page.goto("/");
    await page.waitForURL(/\/setup|\/login/);
    test.skip(!page.url().includes("/setup") && process.env.WRAITH_E2E_SKIP_SETUP === "1", "instance is already set up");
    if (!page.url().includes("/setup")) {
      // Already set up: bootstrap through the login endpoint for later specs.
      const response = await page.request.post("/api/v1/auth/login", { data: { username: adminUsername, password: PASSWORD } });
      if (response.ok()) csrf = (await response.json()).csrf;
      return;
    }
    await page.getByLabel(/setup token/i).fill(SETUP_TOKEN);
    await page.getByLabel(/workspace name/i).fill("E2E Workspace");
    await page.getByLabel(/^username/i).fill(adminUsername);
    await page.getByLabel(/^password/i).fill(PASSWORD);
    await page.getByRole("button", { name: /finish setup|create|complete/i }).click();
    await page.waitForURL((url) => !url.pathname.startsWith("/setup"), { timeout: 20_000 });
    const session = await apiJson(await page.request.get("/api/v1/auth/session"));
    csrf = session.csrf;
    expect(session.user).toBe(adminUsername);
    expect(session.workspace_name).toBe("E2E Workspace");
  });

  test("invite link lets a teammate accept and sign in", async ({ page, browser }) => {
    if (!csrf) {
      const response = await page.request.post("/api/v1/auth/login", { data: { username: adminUsername, password: PASSWORD } });
      csrf = (await apiJson(response)).csrf;
    }
    const invite = await apiJson(await page.request.post("/api/v1/invites", {
      headers: { "X-CSRF-Token": csrf },
      data: { email: "teammate@example.com", role: "operator" },
    }));
    expect(invite.url).toContain("/invite/");
    const invitePath = new URL(invite.url, test.info().project.use.baseURL).pathname;

    const teammate = await browser.newPage();
    await teammate.goto(invitePath);
    await teammate.getByLabel(/username/i).fill("teammate");
    await teammate.getByLabel(/^password/i).fill(PASSWORD);
    await teammate.getByRole("button", { name: /accept|create account|join/i }).click();
    await teammate.waitForURL((url) => !url.pathname.startsWith("/invite/"), { timeout: 20_000 });
    const session = await apiJson(await teammate.request.get("/api/v1/auth/session"));
    expect(session.user).toBe("teammate");
    expect(session.role).toBe("operator");
    await teammate.close();
  });

  test("SSO bootstrap entry is shown when OIDC is configured", async ({ page }) => {
    await page.route("**/api/v1/auth/providers", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ sso_enabled: true, button_label: "Sign in with E2E SSO", local_enabled: true }),
    }));
    // Stub the provider redirect so the test never leaves Wraith.
    await page.route("**/api/v1/auth/oidc/login*", (route) => route.fulfill({
      status: 200,
      contentType: "text/html",
      body: "<html><body>IdP login placeholder</body></html>",
    }));
    await page.goto("/login");
    const sso = page.getByRole("link", { name: /Sign in with E2E SSO/i }).or(page.getByRole("button", { name: /Sign in with E2E SSO/i }));
    await expect(sso).toBeVisible();
    await sso.click();
    await expect(page.getByText("IdP login placeholder")).toBeVisible();
  });

  test("workspace switcher changes the active workspace and /w/:slug selects it", async ({ page }) => {
    await login(page, adminUsername, PASSWORD);
    const session = await apiJson(await page.request.get("/api/v1/auth/session"));
    csrf = session.csrf;
    const created = await apiJson(await page.request.post("/api/v1/workspaces", {
      headers: { "X-CSRF-Token": csrf, "X-Wraith-Workspace": "" },
      data: { name: "Research E2E", slug: "research-e2e" },
    }));
    expect(created.workspace.slug).toBe("research-e2e");

    await page.reload();
    const switcher = page.getByLabel("Active workspace");
    await expect(switcher).toBeVisible();
    await Promise.all([
      page.waitForURL((url) => url.pathname === "/"),
      switcher.selectOption(String(created.workspace.id)),
    ]);
    await expect(page.getByLabel("Active workspace")).toHaveValue(String(created.workspace.id));
    const switched = await apiJson(await page.request.get("/api/v1/auth/session"));
    expect(switched.workspace_slug).toBe("research-e2e");

    // /w/:slug redirects to the page and pins the workspace cookie.
    await page.goto("/w/research-e2e/sources");
    await expect(page).toHaveURL(/\/sources$/);
    const cookies = await page.context().cookies();
    expect(cookies.find((cookie) => cookie.name === "wraith_workspace")?.value).toBe("research-e2e");
    await page.goto("/settings/workspaces");
    await expect(page.getByRole("heading", { name: "Workspaces" })).toBeVisible();
    await expect(page.getByText("Research E2E").first()).toBeVisible();
  });
});
