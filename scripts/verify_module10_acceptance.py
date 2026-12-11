"""Consolidated Module 10 Playwright E2E acceptance suite (Scenarios A-L + Production SPA + Responsive + Axe-Core)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.request import urlopen

from playwright.sync_api import BrowserContext, ConsoleMessage, Page, expect, sync_playwright
from sqlalchemy import create_engine, func, select, text

ROOT_DIR = Path(__file__).resolve().parents[1]
API_DIR = ROOT_DIR / "apps" / "api"
WEB_DIR = ROOT_DIR / "apps" / "web"
AXE_PATH = WEB_DIR / "node_modules" / "axe-core" / "axe.min.js"
EVIDENCE_DIR = Path(
    r"C:\Users\ishaq\.gemini\antigravity\brain\79328403-e804-4e81-981a-b0523d115a1e\m10_evidence"
)

API_PORT = 8010
WEB_PORT = 4173
BASE_URL = f"http://127.0.0.1:{WEB_PORT}"
API_BASE = f"http://127.0.0.1:{API_PORT}"


def _db_url() -> str:
    sys.path.insert(0, str(API_DIR))
    from app.core.config import Settings

    return Settings().sqlalchemy_database_url


def _wait_http_ok(url: str, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=3.0) as resp:
                if 200 <= resp.status < 500:
                    return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.5)
    raise RuntimeError(f"Service did not become reachable at {url}: {last_err}")


def _wait_readiness_ok(timeout: float = 60.0, *, require_worker: bool = True) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urlopen(f"{API_BASE}/api/health/ready", timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                worker_ok = (not require_worker) or data.get("checks", {}).get("worker", {}).get("status") == "ok"
                if data.get("status") == "ready" and data.get("chat_ready") and worker_ok:
                    return data
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    raise RuntimeError("Backend /api/health/ready did not report ready (with active worker) within timeout.")


def _spawn_api() -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["AUTH_TRUSTED_ORIGINS"] = (
        f"http://127.0.0.1:{WEB_PORT},http://localhost:{WEB_PORT},"
        f"http://127.0.0.1:{API_PORT},http://localhost:{API_PORT}"
    )
    env["CORS_ORIGINS"] = f"http://127.0.0.1:{WEB_PORT},http://localhost:{WEB_PORT}"
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(API_PORT),
        ],
        cwd=str(API_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _spawn_worker() -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["WORKER_POLL_INTERVAL_SECONDS"] = "0.25"
    return subprocess.Popen(
        [sys.executable, "-m", "app.worker"],
        cwd=str(API_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _spawn_preview() -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["VITE_API_PROXY_TARGET"] = API_BASE
    pnpm_cmd = "pnpm.cmd" if os.name == "nt" else "pnpm"
    return subprocess.Popen(
        [pnpm_cmd, "run", "preview", "--", "--host", "127.0.0.1", "--port", str(WEB_PORT), "--strictPort"],
        cwd=str(WEB_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _stop_proc(proc: subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=4)


def _register_account(page: Page, username: str, password: str) -> None:
    page.goto(f"{BASE_URL}/register", wait_until="networkidle")
    page.locator("#register-username").fill(username)
    page.locator("#register-password").fill(password)
    page.locator("#register-confirm-password").fill(password)
    page.get_by_role("button", name="Create account").click()
    expect(page).to_have_url(f"{BASE_URL}/aura", timeout=20000)


def _sign_in_account(page: Page, username: str, password: str) -> None:
    page.goto(f"{BASE_URL}/login", wait_until="networkidle")
    page.locator("#login-username").fill(username)
    page.locator("#login-password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(f"{BASE_URL}/aura", timeout=20000)


def _send_chat_message(page: Page, text_val: str, system_label: str = "AURA") -> None:
    composer = page.locator(f'textarea[id="composer-{system_label}"]')
    expect(composer).to_be_visible(timeout=15000)
    composer.fill(text_val)
    send_btn = page.get_by_role("button", name=f"Send message to {system_label}")
    expect(send_btn).to_be_enabled(timeout=15000)
    send_btn.click()


def _wait_assistant_count(page: Page, expected_count: int, timeout_ms: int = 120000) -> None:
    expect(page.locator('[data-testid="message-bubble-assistant"]')).to_have_count(
        expected_count, timeout=timeout_ms
    )
    # Wait for active pipeline indicator & Stop button to clear (run finalized)
    expect(page.get_by_role("button", name="Stop generating response")).to_have_count(
        0, timeout=timeout_ms
    )


def _check_viewport_and_axe(
    page: Page, label: str, width: int, height: int, *, run_axe: bool = True, screenshot_name: str | None = None
) -> list[dict[str, Any]]:
    page.set_viewport_size({"width": width, "height": height})
    page.wait_for_timeout(150)
    overflow = page.evaluate(
        "() => ({ scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth })"
    )
    assert overflow["scrollW"] <= overflow["innerW"] + 1, (
        f"Horizontal overflow at {label} ({width}x{height}): {overflow}"
    )
    if screenshot_name:
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(EVIDENCE_DIR / screenshot_name), full_page=False)
    violations: list[dict[str, Any]] = []
    if run_axe and AXE_PATH.is_file():
        axe_src = AXE_PATH.read_text(encoding="utf-8")
        page.evaluate(axe_src)
        res = page.evaluate(
            """async () => {
              const r = await axe.run(document, { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] } });
              return r.violations.map(v => ({
                id: v.id,
                impact: v.impact,
                help: v.help,
                nodes: v.nodes.map(n => ({ target: n.target, html: n.html.slice(0, 160), summary: n.failureSummary }))
              }));
            }"""
        )
        serious = [v for v in res if v.get("impact") in ("critical", "serious")]
        assert not serious, f"Axe serious/critical violations at {label} ({width}x{height}): {serious}"
        violations = res
    return violations


def _delete_account_in_settings(page: Page, password: str) -> None:
    page.goto(f"{BASE_URL}/settings", wait_until="networkidle")
    page.get_by_role("button", name="Delete account").click()
    pwd = page.locator("#delete-account-password")
    expect(pwd).to_be_visible(timeout=10000)
    pwd.fill(password)
    page.get_by_role("button", name="Delete account permanently").click()
    expect(page).to_have_url(f"{BASE_URL}/login", timeout=20000)


def _cleanup_stray_pw_accounts(db_url: str, usernames: list[str]) -> int:
    engine = create_engine(db_url)
    with engine.begin() as conn:
        count = int(
            conn.execute(
                text("SELECT COUNT(*) FROM users WHERE username = ANY(:names)"),
                {"names": usernames},
            ).scalar_one()
        )
        return count


def _force_delete_if_leftover(db_url: str, usernames: list[str], password: str) -> None:
    sys.path.insert(0, str(API_DIR))
    from sqlalchemy.orm import sessionmaker
    from app.core.config import Settings
    from app.db.models import User
    from app.services.account_controls import delete_account_permanently

    s = Settings()
    engine = create_engine(db_url)
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as db:
        rows = db.execute(select(User).where(User.username.in_(usernames))).scalars().all()
        for u in rows:
            delete_account_permanently(db, user_id=u.id, password=password, settings=s)
            db.commit()


def _seed_paginated_conversation(db_url: str, username: str, message_pairs: int = 28) -> str:
    sys.path.insert(0, str(API_DIR))
    from sqlalchemy.orm import sessionmaker
    from app.db.coordination import append_conversation_message
    from app.db.models import Conversation, Run, User

    engine = create_engine(db_url)
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as db:
        user = db.execute(select(User).where(User.username == username)).scalar_one()
        conv = Conversation(
            user_id=user.id,
            system_type="aura",
            title="Paginated History Thread",
        )
        db.add(conv)
        db.flush()
        for i in range(1, message_pairs + 1):
            run = Run(
                user_id=user.id,
                conversation_id=conv.id,
                system_type="aura",
                status="completed",
                model_name="qwen2.5:1.5b",
                generation_config={},
                prompt_bundle_version="aura-m10-e2e",
            )
            db.add(run)
            db.flush()
            um = append_conversation_message(
                db,
                conversation_id=conv.id,
                user_id=user.id,
                role="user",
                content=f"Paginated user prompt {i}",
                run_id=run.id,
            )
            am = append_conversation_message(
                db,
                conversation_id=conv.id,
                user_id=user.id,
                role="assistant",
                content=f"Paginated assistant reply {i}",
                run_id=run.id,
            )
            run.user_message_id = um.id
            run.assistant_message_id = am.id
        db.commit()
        return str(conv.id)


def main() -> int:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    db_url = _db_url()
    suffix = uuid.uuid4().hex[:8]
    user_a = f"pw_m10_a_{suffix}"
    user_b = f"pw_m10_b_{suffix}"
    password = "Module10Password123!"

    api_proc: subprocess.Popen[str] | None = None
    worker_proc: subprocess.Popen[str] | None = None
    preview_proc: subprocess.Popen[str] | None = None

    results: dict[str, Any] = {}
    console_errors: list[str] = []
    page_errors: list[str] = []
    server_5xx: list[str] = []

    try:
        api_proc = _spawn_api()
        _wait_http_ok(f"{API_BASE}/api/health")
        worker_proc = _spawn_worker()
        _wait_readiness_ok(timeout=60.0)
        preview_proc = _spawn_preview()
        _wait_http_ok(f"{BASE_URL}/login")

        with tempfile.TemporaryDirectory() as tmpdir:
            doc_path = Path(tmpdir) / "m10_notes.md"
            doc_path.write_text(
                "# AURA Module 10 Verification Notes\n\n"
                "The canonical checksum token is AURA-CHECKSUM-9042.\n"
                "Pgvector listens on port 5433 in local infrastructure.\n",
                encoding="utf-8",
            )

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context: BrowserContext = browser.new_context(
                    viewport={"width": 1440, "height": 900},
                    accept_downloads=True,
                )
                context.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE_URL)
                page = context.new_page()

                def attach_listeners(pg: Page) -> None:
                    def _on_console(msg: ConsoleMessage) -> None:
                        if msg.type != "error":
                            return
                        # Chromium logs expected 401 (/api/auth/me) and intentional 404 probes
                        if (
                            "status of 401 (Unauthorized)" in msg.text
                            or "status of 404 (Not Found)" in msg.text
                        ):
                            return
                        console_errors.append(msg.text)

                    pg.on("console", _on_console)
                    pg.on("pageerror", lambda err: page_errors.append(str(err)))
                    pg.on(
                        "response",
                        lambda resp: server_5xx.append(f"{resp.status} {resp.url}")
                        if resp.status >= 500 and "/api/health/ready" not in resp.url
                        else None,
                    )

                attach_listeners(page)

                # === Scenario K: Production SPA routes, missing routes & zero secrets in localStorage ===
                _register_account(page, user_a, password)
                ls_dump = page.evaluate("() => JSON.stringify(localStorage)")
                assert "aura_csrf" not in ls_dump and "session" not in ls_dump.lower(), ls_dump

                page.goto(f"{BASE_URL}/preview", wait_until="networkidle")
                expect(page.get_by_text("Page not found")).to_be_visible(timeout=10000)
                page.goto(f"{BASE_URL}/nonexistent-m10-route", wait_until="networkidle")
                expect(page.get_by_text("Page not found")).to_be_visible(timeout=10000)

                page.goto(f"{BASE_URL}/evaluation", wait_until="networkidle")
                expect(page.get_by_text("Evaluation", exact=False).first).to_be_visible(timeout=10000)
                results["scenario_k_production_spa"] = True

                # === Scenario A & B: Persistent concise -> turn override detailed -> concise fallback ===
                page.goto(f"{BASE_URL}/aura", wait_until="networkidle")
                _send_chat_message(page, "I prefer concise answers from now on.", "AURA")
                _wait_assistant_count(page, 1)
                expect(
                    page.locator('[data-testid="preference-value-answer_length-persistent"]')
                ).to_have_text("concise", timeout=15000)
                page.get_by_role("tab", name="This response").click()
                expect(
                    page.locator('[data-testid="this-response-applied-preferences"]')
                ).to_contain_text("concise", timeout=15000)
                aura_conv_url = page.url
                aura_conv_id = aura_conv_url.split("c=")[1].split("&")[0]

                # Turn override
                _send_chat_message(
                    page, "For this answer only, explain gradient descent in detail.", "AURA"
                )
                _wait_assistant_count(page, 2)
                expect(
                    page.locator('[data-testid="this-response-applied-preferences"]')
                ).to_contain_text("detailed", timeout=15000)

                # Subsequent turn reverts to concise
                _send_chat_message(page, "What is a hash table?", "AURA")
                _wait_assistant_count(page, 3)
                expect(
                    page.locator('[data-testid="this-response-applied-preferences"]')
                ).to_contain_text("concise", timeout=15000)
                results["scenario_a_b_state_and_override"] = True

                # === Scenario F & G: Historical inspector, Return to latest, Copy, Edit/Forget/End task ===
                # Copy assistant #3
                copy_btns = page.get_by_role("button", name="Copy response text")
                expect(copy_btns.first).to_be_visible()
                copy_btns.last.click()
                expect(page.get_by_text("Copied").first).to_be_visible(timeout=5000)

                # Historical turn inspection (click Inspect turn on Turn #1)
                inspect_btns = page.get_by_role("button", name="Inspect turn")
                inspect_btns.first.click()
                expect(page.locator('[data-testid="historical-turn-banner"]')).to_be_visible(
                    timeout=10000
                )
                page.get_by_role("button", name="Return to latest").click()
                expect(page.locator('[data-testid="historical-turn-banner"]')).to_have_count(0)

                # Add manual preference, Edit, Forget, Start task & End task
                page.get_by_role("tab", name="Your preferences").click()
                page.get_by_role("button", name="Add preference").click()
                page.locator("#state-field-select").select_option("language")
                page.locator("#state-value-input").fill("en")
                page.get_by_role("button", name="Save preference").click()
                expect(page.locator('[data-testid="preference-value-language-persistent"]')).to_have_text(
                    "en", timeout=10000
                )
                page.get_by_role("button", name="Edit Language").click()
                page.locator("#state-value-input").fill("es")
                page.get_by_role("button", name="Save changes").click()
                expect(page.locator('[data-testid="preference-value-language-persistent"]')).to_have_text(
                    "es", timeout=10000
                )
                page.get_by_role("button", name="Forget Language").click()
                page.get_by_role("button", name="Forget preference", exact=True).click()
                expect(page.get_by_role("button", name="Forget Language")).to_have_count(0)

                page.get_by_role("tab", name="Changes").click()
                if page.get_by_role("button", name="End task").count() == 0:
                    page.get_by_role("button", name="Start task").click()
                    page.locator("#task-goal-input").fill("Module 10 E2E task")
                    page.get_by_role("button", name="Start task").last.click()
                    expect(page.get_by_role("button", name="End task")).to_be_visible(timeout=10000)
                page.get_by_role("button", name="End task").click()
                expect(page.get_by_role("button", name="End task")).to_have_count(0, timeout=10000)
                results["scenario_f_g_inspector_and_controls"] = True

                # === Bounded pagination test ("Load older messages") ===
                pag_conv_id = _seed_paginated_conversation(db_url, user_a, message_pairs=28)
                page.goto(f"{BASE_URL}/aura?c={pag_conv_id}", wait_until="networkidle")
                load_older_btn = page.locator('[data-testid="load-older-messages"]')
                expect(load_older_btn).to_be_visible(timeout=10000)
                expect(page.locator('[data-testid="message-bubble-assistant"]')).to_have_count(25)
                load_older_btn.click()
                expect(load_older_btn).to_have_count(0, timeout=10000)
                expect(page.locator('[data-testid="message-bubble-assistant"]')).to_have_count(28)
                results["pagination_load_older_messages"] = True

                # === Scenario D: Upload -> Ready -> Document Diagnostic & Cited AURA Chat -> Source Viewer ===
                page.goto(f"{BASE_URL}/documents", wait_until="networkidle")
                page.locator('input[type="file"]').set_input_files(str(doc_path))
                expect(page.get_by_text("m10_notes.md").first).to_be_visible(timeout=15000)
                expect(page.get_by_text("Ready", exact=True).first).to_be_visible(timeout=60000)

                # Ask document diagnostic citation check
                page.locator("#rag-diagnostic-query").fill(
                    "What is the canonical checksum token in m10_notes.md?"
                )
                page.get_by_role("button", name="Ask selected").click()
                cite_toggle = page.get_by_role("button", name="Cited sources", exact=False).first
                expect(cite_toggle).to_be_visible(timeout=90000)
                if cite_toggle.get_attribute("aria-expanded") != "true":
                    cite_toggle.click()
                expect(
                    page.get_by_text("Source references match the retrieved passages", exact=False)
                ).to_be_visible(timeout=10000)
                page.get_by_role("button", name="View source").first.click()
                expect(page.get_by_text("Exact retrieved excerpt")).to_be_visible(timeout=10000)
                page.keyboard.press("Escape")
                expect(page.get_by_text("Exact retrieved excerpt")).to_have_count(0)

                # Cited answer in real AURA chat + reload check
                page.goto(f"{BASE_URL}/aura", wait_until="networkidle")
                page.get_by_role("button", name="Select documents for this turn").click()
                page.get_by_role("button", name="m10_notes.md").click()
                page.get_by_role("button", name="Done").click()
                _send_chat_message(
                    page,
                    "According to m10_notes.md, what is the canonical checksum token?",
                    "AURA",
                )
                _wait_assistant_count(page, 1)
                cited_conv_url = page.url
                chat_cite_toggle = page.get_by_role("button", name="Cited sources", exact=False).first
                expect(chat_cite_toggle).to_be_visible(timeout=15000)
                if chat_cite_toggle.get_attribute("aria-expanded") != "true":
                    chat_cite_toggle.click()
                page.get_by_role("button", name="View source").first.click()
                expect(page.get_by_text("Exact retrieved excerpt")).to_be_visible(timeout=10000)
                page.keyboard.press("Escape")
                page.reload(wait_until="networkidle")
                expect(page.get_by_text("Cited sources", exact=False).first).to_be_visible(
                    timeout=15000
                )
                results["scenario_d_upload_cited_chat_viewer"] = True

                # === Scenario E: Stop -> reload -> explicit Retry ===
                _send_chat_message(
                    page,
                    "Write a comprehensive guide explaining relational database B-tree indexing step by step.",
                    "AURA",
                )
                stop_btn = page.get_by_role("button", name="Stop generating response")
                expect(stop_btn).to_be_visible(timeout=15000)
                stop_btn.click()
                expect(page.get_by_text("Stopped", exact=True).first).to_be_visible(timeout=30000)
                page.reload(wait_until="networkidle")
                expect(page.get_by_text("Stopped", exact=True).first).to_be_visible(timeout=15000)
                retry_btn = page.get_by_role("button", name="Retry failed response").first
                expect(retry_btn).to_be_visible(timeout=10000)
                retry_btn.click()
                expect(page.get_by_text("Stopped", exact=True)).to_have_count(0, timeout=120000)
                _wait_assistant_count(page, 2, timeout_ms=120000)
                results["scenario_e_stop_reload_retry"] = True

                # === Scenario C: S4 fixed profile & snapshot immutability + system mismatch guard ===
                page.goto(f"{BASE_URL}/s4", wait_until="networkidle")
                expect(page.locator("#aura-inspector-panel")).to_have_count(0)
                _send_chat_message(page, "Define binary search briefly.", "S4 · Fixed profile")
                _wait_assistant_count(page, 1)
                s4_hash_1 = page.locator('[data-testid="s4-profile-hash"]').inner_text()
                s4_conv_id = page.url.split("c=")[1].split("&")[0]

                # Update S4 profile in Settings
                page.goto(f"{BASE_URL}/settings", wait_until="networkidle")
                page.locator("#s4-notes").fill(f"Updated S4 notes {suffix}")
                page.get_by_role("button", name="Save S4 profile").click()
                expect(page.get_by_text("Settings saved to your PostgreSQL account.")).to_be_visible(
                    timeout=15000
                )

                # Reopen old S4 thread -> frozen snapshot hash must NOT change
                page.goto(f"{BASE_URL}/s4?c={s4_conv_id}", wait_until="networkidle")
                expect(page.locator('[data-testid="s4-profile-hash"]')).to_have_text(
                    s4_hash_1, timeout=10000
                )
                # Wrong system URL guard
                page.goto(f"{BASE_URL}/s1?c={s4_conv_id}", wait_until="networkidle")
                expect(page.get_by_text("belongs to S4", exact=False).first).to_be_visible(
                    timeout=10000
                )
                # Deleted/missing conversation URL guard
                page.goto(
                    f"{BASE_URL}/aura?c=00000000-0000-0000-0000-000000000000",
                    wait_until="networkidle",
                )
                expect(page.locator('[data-testid="conversation-unavailable-banner"]')).to_be_visible(
                    timeout=10000
                )
                results["scenario_c_s1_s4_isolation_and_guards"] = True

                # === Scenario J: Responsive viewports + Light/Dark + Axe-Core ===
                page.goto(aura_conv_url, wait_until="networkidle")
                _check_viewport_and_axe(
                    page, "aura-desktop-1440-light", 1440, 900, screenshot_name="m10_aura_1440_light.png"
                )
                # Switch to dark mode in Settings for dark-mode audit
                page.goto(f"{BASE_URL}/settings", wait_until="networkidle")
                page.get_by_role("button", name="Dark", exact=True).click()
                _check_viewport_and_axe(
                    page, "settings-desktop-1440-dark", 1440, 900, screenshot_name="m10_settings_1440.png"
                )

                page.goto(aura_conv_url, wait_until="networkidle")
                _check_viewport_and_axe(
                    page, "aura-desktop-1440-dark", 1440, 900, screenshot_name="m10_aura_1440_dark.png"
                )
                _check_viewport_and_axe(page, "aura-1024", 1024, 768, run_axe=False)
                _check_viewport_and_axe(page, "aura-768", 768, 1024, run_axe=False)
                _check_viewport_and_axe(
                    page, "aura-mobile-390", 390, 844, screenshot_name="m10_aura_390_dark.png"
                )
                _check_viewport_and_axe(page, "aura-mobile-360", 360, 780, run_axe=False)
                page.set_viewport_size({"width": 1440, "height": 900})

                page.goto(f"{BASE_URL}/documents", wait_until="networkidle")
                _check_viewport_and_axe(
                    page, "docs-desktop-1440", 1440, 900, screenshot_name="m10_docs_1440.png"
                )
                _check_viewport_and_axe(page, "docs-mobile-360", 360, 780, run_axe=False)

                page.goto(f"{BASE_URL}/settings", wait_until="networkidle")
                page.get_by_role("button", name="Light", exact=True).click()
                page.set_viewport_size({"width": 1440, "height": 900})
                results["scenario_j_responsive_and_axe"] = True

                # === Scenario H: Export JSON + Capture pause + Clear saved preferences -> erased notice ===
                with page.expect_download(timeout=20000) as dl_info:
                    page.get_by_role("button", name="Export data (JSON)").click()
                dl = dl_info.value
                dl_path = Path(tmpdir) / "export.json"
                dl.save_as(str(dl_path))
                exported = json.loads(dl_path.read_text(encoding="utf-8"))
                assert "state_items" in exported and "runs" in exported and "conversations" in exported

                page.get_by_role("button", name="Clear saved preferences").click()
                page.get_by_role("button", name="Clear preferences", exact=True).click()
                expect(
                    page.get_by_text("Saved preferences cleared", exact=False)
                ).to_be_visible(timeout=20000)

                # Historical snapshot on aura_conv_url must now explain erasure truthfully
                page.goto(aura_conv_url, wait_until="networkidle")
                page.get_by_role("tab", name="This response").click()
                expect(page.locator('[data-testid="erased-snapshot-notice"]')).to_be_visible(
                    timeout=15000
                )
                results["scenario_h_export_clear_erasure"] = True

                # === Scenario I: Multi-tab document pruning, cross-tab logout & Account B isolation ===
                page2 = context.new_page()
                attach_listeners(page2)
                page2.goto(f"{BASE_URL}/aura", wait_until="networkidle")
                page2.locator("main").get_by_role("button", name="Select documents for this turn").click()
                page2.locator("main").get_by_role("button", name="m10_notes.md", exact=True).click()
                page2.locator("main").get_by_role("button", name="Done", exact=True).click()

                # Delete document in Tab 1 -> Tab 2 updates cleanly
                page.goto(f"{BASE_URL}/documents", wait_until="networkidle")
                doc_btn = page.locator("main").get_by_text("m10_notes.md", exact=True).first
                expect(doc_btn).to_be_visible(timeout=10000)
                doc_btn.click()
                page.locator("main").get_by_role("button", name="Delete document").click()
                page.get_by_role("button", name="Confirm delete").click()
                expect(page.get_by_text("Deleted document", exact=False)).to_be_visible(timeout=15000)
                page2.bring_to_front()
                expect(page2.locator('[data-testid="document-selection-notice"]')).to_be_visible(
                    timeout=10000
                )

                # Sign out Tab 1 and register Account B -> Tab 2 syncs & cross-owner blocked
                page.goto(f"{BASE_URL}/settings", wait_until="networkidle")
                page.get_by_role("button", name="Sign out").first.click()
                expect(page).to_have_url(f"{BASE_URL}/login", timeout=15000)

                _register_account(page, user_b, password)
                page2.bring_to_front()
                page2.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
                expect(
                    page2.locator('[data-testid="message-bubble-assistant"]')
                ).to_have_count(0, timeout=15000)

                page.goto(aura_conv_url, wait_until="networkidle")
                expect(page.locator('[data-testid="conversation-unavailable-banner"]')).to_be_visible(
                    timeout=15000
                )
                page2.close()
                results["scenario_i_multitab_and_account_isolation"] = True

                # === Scenario L: Worker outage & recovery ===
                _stop_proc(worker_proc)
                worker_proc = None
                page.goto(f"{BASE_URL}/s1", wait_until="networkidle")
                _send_chat_message(page, "What is 2 + 2?", "S1 · Question only")
                expect(page.locator('[data-testid="queued-worker-warning"]')).to_be_visible(
                    timeout=25000
                )

                # Restart worker and verify queued turn finishes!
                worker_proc = _spawn_worker()
                _wait_assistant_count(page, 1, timeout_ms=120000)
                results["scenario_l_worker_outage_and_recovery"] = True

                # Cleanly delete Account B and Account A via UI Settings Delete Account dialog
                _delete_account_in_settings(page, password)
                _sign_in_account(page, user_a, password)
                _delete_account_in_settings(page, password)

                context.close()
                browser.close()

        assert not console_errors, f"Console errors observed: {console_errors}"
        assert not page_errors, f"Uncaught page errors observed: {page_errors}"
        assert not server_5xx, f"HTTP 5xx responses observed: {server_5xx}"

        leftovers = _cleanup_stray_pw_accounts(db_url, [user_a, user_b])
        assert leftovers == 0, f"Stray test accounts remained in aura_db: {leftovers}"
        print(json.dumps({"results": results, "PW_M10_LEFTOVERS": leftovers}, indent=2))
        print("PLAYWRIGHT_M10_ALL_OK")
        return 0
    finally:
        _stop_proc(preview_proc)
        _stop_proc(worker_proc)
        _stop_proc(api_proc)
        try:
            if _cleanup_stray_pw_accounts(db_url, [user_a, user_b]) > 0:
                _force_delete_if_leftover(db_url, [user_a, user_b], password)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
