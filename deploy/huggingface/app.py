"""Entry point for the free Hugging Face Gradio Space."""

import os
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
        from transformers import pipeline

        recognizer = pipeline("automatic-speech-recognition", model="openai/whisper-base", device=0)
        return recognizer(audio, chunk_length_s=15)["text"]

    with gr.Blocks(title="SunoSentry Voice Dispatch") as demo:
        gr.Markdown("# SunoSentry Voice Dispatch\n\n[Open the caller workspace](/desk)")
        gr.Markdown("### Optional GPU speech lab\nThis sends the selected audio to the Space. Use a short fictional recording.")
        sample = gr.Audio(type="filepath", sources=["upload"], max_length=15)
        output = gr.Textbox(label="Whisper transcript")
        gr.Button("Transcribe with ZeroGPU").click(transcribe_sample, inputs=sample, outputs=output)
    demo.launch(server_name="0.0.0.0", ssr_mode=False, prevent_thread_lock=True, quiet=True)
    product_routes = [r for r in app.router.routes if r.path.startswith(('/desk', '/dispatch', '/app', '/v1', '/health'))]
    demo.app.router.routes[0:0] = product_routes

    def maintain():
        import asyncio

        async def run():
            async with app.router.lifespan_context(app):
                await asyncio.Event().wait()

        asyncio.run(run())

    threading.Thread(target=maintain, daemon=True).start()
    demo.block_thread()


if __name__ == "__main__":
    main()
