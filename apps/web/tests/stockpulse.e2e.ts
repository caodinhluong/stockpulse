import { expect, test } from "@playwright/test";

test.describe.serial("StockPulse v2.0 Full-Stack Supply Chain Console (Real Chromium + FastAPI + TimescaleDB)", () => {
  test("1. RBAC AuthGate enforcement: VIEWER read-only vs SUPPLY_ADMIN + LIVE SSE", async ({
    page,
  }) => {
    await page.goto("/");

    // Login as read-only VIEWER
    await page.getByTestId("demo-login-viewer").click();
    await expect(page.getByTestId("active-role")).toHaveText("VIEWER");
    await expect(page.getByTestId("sse-status")).toContainText("LIVE SSE");

    // VIEWER sees read-only notice on forecast tab & cannot commit POs on optimizer tab
    await expect(page.getByTestId("viewer-readonly-notice")).toBeVisible();
    await page.getByTestId("tab-optimizer").click();
    await expect(page.getByTestId("btn-commit-po")).toHaveCount(0);

    // Switch role to SUPPLY_ADMIN
    await page.getByTestId("logout-btn").click();
    await page.getByTestId("demo-login-admin").click();
    await expect(page.getByTestId("active-role")).toHaveText("SUPPLY_ADMIN");
    await expect(page.getByTestId("sse-status")).toContainText("LIVE SSE");
  });

  test("2. POS sales hypertable ingest, optimizer PO commit, CFO approve, & row-locked goods receipt", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("demo-login-admin").click();
    await expect(page.getByTestId("active-role")).toHaveText("SUPPLY_ADMIN");

    // Select SKU-AC-005 explicitly & ingest daily POS sale into TimescaleDB hypertable
    await page.getByTestId("sku-card-SKU-AC-005").click();
    await expect(page.getByTestId("selected-sku-code")).toHaveText("SKU-AC-005");
    await expect(page.getByTestId("input-sale-units")).toBeVisible();
    await page.getByTestId("input-sale-units").fill("10");
    await page.getByTestId("btn-log-sale").click();
    await expect(page.getByTestId("status-banner")).toContainText("Ingested 10 sold");

    // Optimizer tab -> 1-click commit PO(s) -> auto-switches to PO Pipeline
    await page.getByTestId("tab-optimizer").click();
    await expect(page.getByTestId("btn-commit-po")).toBeVisible();
    await page.getByTestId("btn-commit-po").click();
    await expect(page.getByTestId("po-pipeline-list")).toBeVisible();
    await expect(page.getByTestId("status-banner")).toContainText("Committed");

    // Approve seeded SUBMITTED PO-2026-0002
    await expect(page.getByTestId("po-status-PO-2026-0002")).toHaveText("SUBMITTED");
    await page.getByTestId("btn-approve-PO-2026-0002").click();
    await expect(page.getByTestId("po-status-PO-2026-0002")).toHaveText("APPROVED");

    // Receive seeded APPROVED PO-2026-0001 (+40 units into SKU-PC-004: 320 -> 360)
    await expect(page.getByTestId("po-status-PO-2026-0001")).toHaveText("APPROVED");
    await page.getByTestId("btn-receive-PO-2026-0001").click();
    await expect(page.getByTestId("po-status-PO-2026-0001")).toHaveText("RECEIVED");

    // Verify SKU-PC-004 on-hand incremented to 360 on forecast tab
    await page.getByTestId("tab-forecast").click();
    await expect(page.getByTestId("sku-stock-SKU-PC-004")).toContainText("On-hand 360");
  });

  test("3. What-If Supply Shock Simulator & Governance Audit Trail verification", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("demo-login-admin").click();
    await expect(page.getByTestId("active-role")).toHaveText("SUPPLY_ADMIN");

    await page.getByTestId("tab-simulator").click();
    await page.getByTestId("btn-run-shock").click();

    await expect(page.getByTestId("shock-result-panel")).toBeVisible();
    const cashDelta = await page.getByTestId("shock-cash-delta").textContent();
    expect((cashDelta ?? "").trim().length).toBeGreaterThan(2);

    // Governance audit trail records mutations from Journey 2
    const auditText = await page.getByTestId("audit-log-list").textContent();
    expect(auditText).toContain("SALES_INGESTED");
    expect(auditText).toContain("PO_COMMITTED");
    expect(auditText).toContain("PO_APPROVED");
    expect(auditText).toContain("PO_RECEIVED");
  });
});
