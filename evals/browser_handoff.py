"""Two independent Chrome profiles, real WebRTC, generated microphone input only."""

import argparse
import io
import tempfile
import wave
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from sunosentry.voice import speak


def caller_track(path):
    pieces = [
        ("Water is leaking under my kitchen sink.", 1.2),
        ("Actually in the bathroom.", 6),
        ("Yes please.", 7),
    ]
    with wave.open(str(path), "wb") as dest:
        dest.setparams((1, 2, 24000, 0, "NONE", "NONE"))
        for text, gap in pieces:
            dest.writeframes(bytes(int(gap * 24000) * 2))
            with wave.open(io.BytesIO(speak(text, "am_michael"))) as clip:
                dest.writeframes(clip.readframes(clip.getnframes()))
        dest.writeframes(bytes(24000 * 2 * 2))


def exercise(args):
    errors = []
    with tempfile.TemporaryDirectory() as directory, sync_playwright() as p:
        flags = [
            "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream",
            "--autoplay-policy=no-user-gesture-required",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
        ]
        if args.voice:
            path = Path(directory) / "caller.wav"
            caller_track(path)
            flags.append(f"--use-file-for-fake-audio-capture={path}")
        browser = p.chromium.launch(channel=args.channel, args=flags, headless=True)
        caller, desk = (browser.new_page(viewport={"width": 1320, "height": 930}) for _ in range(2))
        for page in (caller, desk):
            page.set_default_timeout(25000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on(
                "response",
                lambda r: (
                    print("HTTP", r.status, r.url.split("/")[-1]) if r.status >= 400 else None
                ),
            )
            page.on("console", lambda m: print(m.type, m.text[:140]) if m.type == "error" else None)

        def click(page, label):
            page.get_by_role("button", name=label, exact=True).click()

        def shot(page, name):
            if args.shots:
                page.screenshot(path=str(args.shots / (name + ".png")), full_page=True)

        try:
            caller.goto(args.url + "/desk")
            expect(caller.get_by_text("Water leak", exact=True)).to_be_visible()
            shot(caller, "caller")
            if args.voice:
                click(caller, "Start voice call")
            else:
                click(caller, "Water leak")
            expect(caller.locator("#proposal")).to_contain_text("kitchen", timeout=18000)
            shot(caller, "review")
            if not args.voice:
                caller.locator("#text").fill("Actually in the bathroom")
                caller.locator("#text").press("Enter")
            expect(caller.locator("#proposal")).to_contain_text("bathroom", timeout=18000)
            if not args.voice:
                click(caller, "Send for review")
            link = caller.get_by_role("link", name="Open dispatch").get_attribute("href")
            desk.goto(link)
            expect(desk.locator(".detail")).to_contain_text("bathroom", timeout=6000)
            shot(desk, "inbox")
            click(desk, "Accept request")
            click(desk, "Join audio")
            click(caller, "Join audio")
            expect(caller.locator("#state")).to_have_text("Two-way audio", timeout=30000)
            expect(desk.locator(".detail")).to_contain_text("Two-way audio", timeout=6000)
            for page in (caller, desk):
                assert page.locator("#remote").evaluate(
                    "el=>el.currentTime>0 && !el.paused && el.srcObject.getAudioTracks()[0].readyState==='live'"
                )
            shot(desk, "connected")
            click(desk, "Mark resolved")
            expect(caller.locator("#state")).to_have_text("Resolved", timeout=10000)
            caller.get_by_role("link", name="Call history").click()
            expect(caller.locator(".log")).to_contain_text("Two-way audio reported", timeout=8000)
            if args.voice:
                expect(caller.locator(".log")).to_contain_text("Reply playback started")
            caller.locator(".log button").last.click()
            shot(caller, "trace")
            caller.set_viewport_size({"width": 390, "height": 844})
            assert caller.evaluate("document.documentElement.scrollWidth <= innerWidth")
            print(caller.locator(".log").inner_text())
            assert not errors, errors
        except Exception:
            for page in [caller, desk]:
                print(page.locator("body").inner_text()[:900])
            print(errors)
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8427")
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--voice", action="store_true")
    parser.add_argument("--shots", type=Path)
    exercise(parser.parse_args())
