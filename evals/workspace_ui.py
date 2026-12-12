"""Exercise private workspace publishing, previews, routing and navigation in Chrome."""

import argparse
import json
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def exercise(url, shots):
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1360, "height": 940}, reduced_motion="reduce")
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(20000)
        expect.set_options(timeout=12000)

        def open_screen(name, selector):
            page.goto(url + "/" + name)
            expect(page.locator(selector).first).to_be_visible()
            assert not re.search(
                r"\b(demo|toy)\b", page.locator("body").inner_text(), re.IGNORECASE
            )
            for width in [360, 390, 768, 820, 1042, 1360]:
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                    width,
                    name,
                )
                if shots and width in (390, 1360):
                    page.screenshot(path=str(shots / f"{name}-{width}.png"), full_page=True)
            print(name, "responsive")

        open_screen("desk", "#choices button")
        open_screen("settings", "#profileForm")
        form = page.locator("#profileForm")

        def field(key):
            return form.locator('[name="' + key + '"]')

        publish = page.locator("#publish")
        expect(publish).to_be_disabled()
        field("name").fill("Linden North")
        field("agent").fill("Nia")
        field("accent").select_option("indigo")
        for voice in ["af_bella", "af_heart", "am_fenrir", "am_michael"]:
            field("voice").select_option(voice)
            page.locator("#preview").evaluate("async a=>{await a.play();a.pause()}")
        field("leakTeam").select_option("Facilities")
        field("leakReview").select_option("true")
        field("wait").fill("240")
        with page.expect_download() as pending:
            page.locator("#download").click()
        exported = pending.value.path()
        parsed = json.loads(exported.read_text())
        assert set(parsed) == {"format", "profile"}
        assert set(parsed["profile"]) == {
            "name",
            "agent",
            "accent",
            "greeting",
            "voice",
            "wait",
            "follow_up",
            "leak",
            "heating",
            "access",
            "general",
        }
        page.locator("#discard").click()
        expect(field("name")).to_have_value("Property services")
        page.locator("#file").set_input_files(
            {"name": "bad.json", "mimeType": "application/json", "buffer": b"{}"}
        )
        expect(page.locator("#fileStatus")).to_contain_text("Could not validate")
        page.locator("#file").set_input_files(exported)
        expect(page.locator("#fileStatus")).to_contain_text("Profile loaded")
        expect(field("name")).to_have_value("Linden North")
        expect(page.locator("#draftFlag")).to_have_text("Unpublished")
        page.locator("#testRoute").click()
        expect(page.locator("#routeResult")).to_contain_text(
            "Facilities · High priority. Team review"
        )
        page.locator("#testIssue").select_option("safety")
        page.locator("#testRoute").click()
        expect(page.locator("#routeResult")).to_contain_text("Safety · Urgent")
        publish.click()
        expect(page.locator("#saved")).to_contain_text("Published version 1")
        page.locator("[data-revert]").first.click()
        expect(field("agent")).to_have_value("Mira")
        expect(page.locator("#draftFlag")).to_have_text("Unpublished")
        page.locator("#discard").click()
        expect(field("agent")).to_have_value("Nia")
        page.goto(url + "/desk")
        expect(page.locator("#messages")).to_contain_text("Nia")
        page.locator('[data-action="water"]').click()
        expect(page.locator("#state")).to_have_text("In queue")
        open_screen("dispatch", ".item")
        expect(page.locator(".detail")).to_contain_text("Facilities")
        expect(page.locator(".detail")).to_contain_text("Team review required")
        page.locator("#stageFilter").select_option("accepted")
        expect(page.locator(".detail")).to_contain_text("No matching requests")
        page.locator("#stageFilter").select_option("")
        expect(page.locator(".item")).to_have_count(1)
        other = browser.new_page()
        other.goto(url + "/dispatch")
        expect(other.locator(".empty")).to_contain_text("Your queue is clear")
        expect(other.locator("#workspaceName")).not_to_contain_text("Linden North")
        other.close()
        page.locator('[data-action="decline"]').click()
        expect(page.locator(".item")).to_have_count(0)
        open_screen("ops", ".log")
        open_screen("lab", "#comparison article")
        page.goto(url + "/settings")
        page.locator("[data-revert]").first.click()
        publish.click()
        expect(page.locator("#saved")).to_contain_text("Published version 2")
        page.goto(url + "/desk")
        expect(page.locator("#workspaceName")).to_have_text("Linden North")
        page.locator('[data-action="reset"]').first.click()
        expect(page.locator("#workspaceName")).to_have_text("Property services")
        expect(page.locator("#choices")).to_contain_text("Water leak")
        assert not errors, errors
        print("Published, restored, isolated, routed; no JS errors.")
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8463")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    exercise(args.url, args.shots)
