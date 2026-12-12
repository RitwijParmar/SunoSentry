"""Entry point for the free Hugging Face Gradio Space."""

import os
import subprocess
import sys
import threading
from pathlib import Path
from zipfile import ZipFile


def main():
    import gradio as gr
    import spaces

    root = Path(__file__).parent
    directory = root / "runtime"
    with ZipFile(root / "sunosentry.zip") as archive:
        archive.extractall(directory)
    sys.path.insert(0, str(directory / "src"))
    os.environ["APP_ROOT"] = str(directory)
    os.environ["PYTHONPATH"] = str(directory / "src")
    from sunosentry.product import create_app

    app = create_app()

    @spaces.GPU(duration=60)
    def transcribe_sample(audio):
        if not audio:
            raise gr.Error("Add a short fictional audio sample first.")
        if Path(audio).stat().st_size > 8_000_000:
            raise gr.Error("Choose a sample under 8 MB.")
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                audio,
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        try:
            duration = float(probe.stdout.strip())
        except ValueError:
            raise gr.Error("The audio format could not be decoded.") from None
        if not 0 < duration <= 15:
            raise gr.Error("Choose a sample up to 15 seconds.")
        from transformers import pipeline

        recognizer = pipeline("automatic-speech-recognition", model="openai/whisper-base", device=0)
        return recognizer(audio, chunk_length_s=15)["text"]

    with gr.Blocks(title="SunoSentry Voice Dispatch") as shell:
        gr.Markdown("# SunoSentry Voice Dispatch\n\n[Open the caller workspace](/desk)")
        gr.Markdown(
            "### Optional GPU speech lab\nThis sends the selected audio to the Space. Use a short fictional recording."
        )
        sample = gr.Audio(type="filepath", sources=["upload"])
        output = gr.Textbox(label="Whisper transcript")
        gr.Button("Transcribe with ZeroGPU").click(transcribe_sample, inputs=sample, outputs=output)
    shell.launch(server_name="0.0.0.0", ssr_mode=False, prevent_thread_lock=True, quiet=True)
    from starlette.routing import Match, Mount

    class Product(Mount):
        def matches(self, scope):
            path = scope.get("path", "")
            if path in {
                "/",
                "/desk",
                "/dispatch",
                "/ops",
                "/lab",
                "/settings",
                "/health",
            } or path.startswith(("/app/", "/v1/")):
                return super().matches(scope)
            return Match.NONE, {}

    # Delegate to the actual ASGI app, including its HTTP/WS handlers and middleware.
    shell.app.router.routes.insert(0, Product("/", app=app))

    def maintain():
        import asyncio

        async def run():
            async with app.router.lifespan_context(app):
                await asyncio.Event().wait()

        asyncio.run(run())

    threading.Thread(target=maintain, daemon=True).start()
    shell.block_thread()


if __name__ == "__main__":
    main()
