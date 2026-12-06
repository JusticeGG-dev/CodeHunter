import hashlib
import json
import os
import platform
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from urllib.request import urlopen

import av

from codehunter.core import scan, settings
from codehunter.web import Jobs
from tests.test_codehunter import VIDEO


def short_video(path):
    with av.open(str(VIDEO)) as source, av.open(str(path), "w") as target:
        source_stream = source.streams.video[0]
        video = target.add_stream("libx264", rate=source_stream.average_rate, options={"crf": "12"})
        video.width, video.height, video.pix_fmt = source_stream.width, source_stream.height, "yuv420p"
        for index, frame in enumerate(source.decode(source_stream)):
            if index == 8:
                break
            for packet in video.encode(frame):
                target.mux(packet)
        for packet in video.encode():
            target.mux(packet)


@contextmanager
def native_workspace(root, *, server_args=()):
    timeout = int(os.environ.get("CODEHUNTER_TEST_WEB_TIMEOUT", "20"))
    with (root / "workspace.log").open("w+", encoding="utf-8") as log:
        process = subprocess.Popen([sys.executable, "-m", "codehunter.web", "--port", "0", "--data", str(root / "jobs"),
                                    *server_args],
                                   stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
                                   env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        started = queue.Queue()
        reader = threading.Thread(target=lambda: started.put(process.stdout.readline()), daemon=True)
        reader.start()
        try:
            try:
                message = started.get(timeout=timeout).strip()
            except queue.Empty as error:
                raise TimeoutError(f"Workspace did not announce its address within {timeout} seconds.") from error
            if not message.startswith("CodeHunter · http://127.0.0.1:"):
                log.seek(0)
                raise RuntimeError(log.read())
            yield message.split()[-1]
        except Exception as error:
            log.seek(0)
            error.add_note(log.read()[-6000:])
            raise
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            reader.join(timeout=3)
            process.stdout.close()


def browser_workspace(origin, video, result, hashes):
    from playwright.sync_api import expect, sync_playwright

    last = result["detections"][-1]
    with sync_playwright() as playwright, playwright.chromium.launch(channel="chrome") as browser:
        page = browser.new_page(viewport={"width": 1360, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(origin)
        page.keyboard.press("Tab")
        skip = page.get_by_role("link", name="Saltar al contenido")
        expect(skip).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator("#home")).to_be_focused()
        page.locator('#workspace-nav a[href="#history"]').press("Enter")
        expect(page.locator("#history")).to_be_focused()
        page.get_by_role("button", name=video.name).click()
        expect(page.locator("#analysis")).to_be_focused()
        expect(page.locator("#workspace-title")).to_have_text(video.name)
        marker = page.locator(f'#timeline button[data-appearance="{last["id"]}"]')
        expect(marker).to_be_visible()
        marker.press("Enter")
        expect(marker).to_be_focused()
        expect(marker).to_have_attribute("aria-current", "true")
        expect(page.locator("#preview-title")).to_have_text(last["text"])
        page.wait_for_function("""time => {
            const player = document.querySelector('#source-player');
            const image = document.querySelector('#preview-frame');
            return player.readyState >= 2 && Math.abs(player.currentTime - time) < 0.05 && image.naturalWidth > 0;
        }""", arg=last["timestamp_ms"] / 1000)
        evidence = page.request.get(page.locator("#preview-frame").evaluate("node => node.src"))
        assert evidence.ok and hashlib.sha256(evidence.body()).hexdigest() == hashes[last["image"]]
        media = page.locator(".workspace-media")
        results = page.locator(".workspace-results")
        assert results.bounding_box()["x"] > media.bounding_box()["x"]
        page.set_viewport_size({"width": 390, "height": 844})
        expect(marker).to_be_visible()
        assert results.bounding_box()["y"] > media.bounding_box()["y"]
        assert not errors, errors
        return {"chrome": browser.version, "widths": [1360, 390], "seek_ms": last["timestamp_ms"], "original_png": True}


class TestPortableWorkspace(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_BROWSER") == "1", "requires Chrome and Playwright")
    def test_workspace_prioritizes_an_appearance_without_hiding_earlier_evidence(self):
        from playwright.sync_api import expect, sync_playwright
        from tests.test_core import frames

        class Engine:
            def analyze(self, image):
                red, _, blue = image.getpixel((0, 0))
                context = "Batch" if red else "Reward" if blue else None
                return {"X2K7-B3L8": (0.9, context + " X2K7-B3L8")} if context else {}

        config = {"kind": "intelligent", "profile": {"examples": ["X2K7-B3L8"], "negative_context": ["batch"]}}
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            for index, schema in enumerate(("actual", "anterior"), 1):
                job_id = str(index) * 32
                directory = root / "jobs" / job_id
                with frames([("red", 0), ("black", 1), ("blue", 2)]):
                    result = scan(None, directory, config, engine=Engine())
                if schema == "anterior":
                    del result["search"]["appearance_relevance"]
                job = {"id": job_id, "name": schema, "state": "done", "acquisition": "stream", "created": index,
                       "config": config, "found": 2, "analyzed": 3, "decoded": 3}
                (directory / "job.json").write_text(json.dumps(job), encoding="utf-8")
                (directory / "result.json").write_text(json.dumps(result), encoding="utf-8")

            with native_workspace(root) as origin, sync_playwright() as pw:
                with pw.chromium.launch(channel="chrome") as browser:
                    page = browser.new_page(viewport={"width": 1360, "height": 900})
                    page.goto(origin + "/#history")
                    page.get_by_role("button", name="actual", exact=True).click()
                    code = page.locator("#detections .detection").filter(has_text="X2K7-B3L8")
                    code.click()
                    preview = page.locator("#preview-frame")
                    expect(preview).to_have_attribute("src", "/jobs/" + "1" * 32 + "/frames/2.png")
                    expect(page.locator("#preview-meta")).to_contain_text("Relevancia de esta aparición")
                    expect(page.locator('#preview-appearances option[value="1"]')).to_contain_text("contexto negativo")
                    page.locator("#preview-appearances").select_option("1")
                    expect(page.locator("#preview-meta")).to_contain_text("baja la prioridad")
                    page.locator("#sort-results").select_option("timeline")
                    code.click()
                    expect(page.locator("#preview-appearances")).to_have_value("1")
                    page.get_by_role("link", name="Historial").click()
                    page.get_by_role("button", name="anterior", exact=True).click()
                    code.click()
                    expect(page.locator("#preview-appearances")).to_have_value("1")
                    expect(page.locator("#preview-meta")).to_contain_text("Relevancia del resultado")
                    expect(page.locator('#preview-appearances option[value="1"]')).not_to_contain_text("contexto negativo")

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_BROWSER") == "1", "requires Chrome and Playwright")
    def test_lab_distinguishes_individual_and_aggregate_reports(self):
        from playwright.sync_api import expect, sync_playwright
        from tests.test_benchmark_lab import example_report

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            report = example_report()
            report["runs"][0].update(ocr_frames=12, reused_frames=84)
            report["runs"].append({**report["runs"][0], "scope": "aggregate", "configuration": "Dos trabajos"})
            report["runs"].append({**report["runs"][0], "configuration": "Verificación selectiva",
                                   "experimental": True, "verification_frames": 20, "empty_fast_verified": 7})
            path = root / "report.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            with native_workspace(root, server_args=("--benchmark-report", str(path))) as origin, sync_playwright() as pw:
                with pw.chromium.launch(channel="chrome") as browser:
                    page = browser.new_page(viewport={"width": 390, "height": 844}, color_scheme="dark")
                    page.goto(origin)
                    page.get_by_role("link", name="Laboratorio").click()
                    expect(page.get_by_role("heading", name="Laboratorio de rendimiento")).to_be_visible()
                    expect(page.get_by_text("Individual · un trabajo").first).to_be_visible()
                    expect(page.get_by_text("Agregado · varios trabajos")).to_be_visible()
                    expect(page.get_by_role("heading", name="Dos trabajos")).to_be_visible()
                    page.get_by_text("Comparar trabajos individuales", exact=True).click()
                    table = page.get_by_role("table")
                    expect(table.get_by_role("rowheader", name="Verificación selectiva · Experimental")).to_be_visible()
                    expect(table.get_by_role("rowheader", name="Dos trabajos")).to_have_count(0)
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                    page.set_viewport_size({"width": 1360, "height": 900})
                    expect(page.get_by_text("96 de 96").first).to_be_visible()
                    expect(page.get_by_text("Uso de GPU").first).to_be_visible()
                    expect(page.get_by_text("Fotogramas reutilizados sin OCR").first).to_be_visible()
                    expect(page.get_by_text("6 FPS", exact=True).first).to_be_visible()

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_BROWSER") == "1", "requires Chrome and Playwright")
    def test_resources_and_paused_evidence_are_visible_in_workspace(self):
        from playwright.sync_api import expect, sync_playwright

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            job_id, attempt_id = "1" * 32, "2" * 32
            directory = root / "jobs" / job_id
            attempt = directory / "paused-evidence" / attempt_id
            attempt.mkdir(parents=True)
            (attempt / "partial.json").write_text('{"detections": [], "evidence_images": 0}')
            (directory / "job.json").write_text(json.dumps({
                "id": job_id, "name": "Control de pausa", "state": "paused", "created": 1,
                "pause_reason": "memory_pressure", "resumable": True, "analyzed": 0,
                "paused_evidence": [{"id": attempt_id, "has_manifest": True, "evidence_images": 0}],
            }))
            with native_workspace(root, server_args=("--resource-profile", "eco")) as origin, sync_playwright() as pw:
                with pw.chromium.launch(channel="chrome") as browser:
                    page = browser.new_page(viewport={"width": 390, "height": 844})
                    page.goto(origin + "/#queue")
                    queue = page.locator("#queue")
                    expect(queue.locator("[data-resource-snapshot]")).to_contain_text("Eco")
                    expect(queue.locator("[data-resource-snapshot]")).to_contain_text("MiB")
                    expect(queue.get_by_role("button", name="Reanudar Control de pausa")).to_be_visible()
                    route = f"/jobs/{job_id}/paused-evidence/{attempt_id}/partial.json"
                    expect(queue.get_by_role("link", name="Evidencia guardada")).to_have_attribute("href", route)
                    self.assertTrue(page.request.get(origin + route).ok)
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                    page.get_by_role("link", name="Ajustes").click()
                    expect(page.locator("#settings [data-resource-snapshot]")).to_contain_text("Pico residente")

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_BROWSER") == "1", "requires Chrome and Playwright")
    def test_profile_placeholders_keep_contrast_in_both_themes(self):
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory() as name, native_workspace(Path(name)) as origin, sync_playwright() as pw:
            with pw.chromium.launch(channel="chrome") as browser:
                for theme in ("light", "dark"):
                    with self.subTest(theme=theme):
                        page = browser.new_page(color_scheme=theme, viewport={"width": 390, "height": 844})
                        page.goto(origin + "/#profiles")
                        ratios = page.locator("#profiles [placeholder]").evaluate_all(r"""fields => fields.map(field => {
                            const luminance = color => {
                                const rgb = color.match(/\d+/g).slice(0, 3).map(value => value / 255);
                                const [red, green, blue] = rgb.map(value => value <= 0.04045
                                    ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
                                return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
                            };
                            const foreground = luminance(getComputedStyle(field, "::placeholder").color);
                            const background = luminance(getComputedStyle(field).backgroundColor);
                            return (Math.max(foreground, background) + 0.05)
                                / (Math.min(foreground, background) + 0.05);
                        })""")
                        page.close()
                        self.assertEqual(len(ratios), 3)
                        self.assertTrue(all(ratio >= 4.5 for ratio in ratios), ratios)

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_BROWSER") == "1", "requires Chrome and Playwright")
    def test_workspace_preferences_and_synchronized_captions(self):
        from playwright.sync_api import expect, sync_playwright
        from codehunter.sdk import Client
        from tests.test_sdk import workspace

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            captions, video = root / "caps.srt", root / "caps.mp4"
            captions.write_text("1\n00:00:00,400 --> 00:00:01,100\nCafé verde\n", encoding="utf-8")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=2",
                            "-i", str(captions), "-c:v", "libx264", "-c:s", "mov_text",
                            "-metadata:s:s:0", "language=spa", str(video)], check=True, capture_output=True)
            with workspace(root) as origin, sync_playwright() as pw:
                client = Client(origin)
                job = client.upload(video, modalities=["subtitles"])
                self.assertEqual(list(client.watch(job, interval=0.1, deadline_seconds=12))[-1]["state"], "done")
                with pw.chromium.launch(channel="chrome") as browser:
                    page = browser.new_page(viewport={"width": 390, "height": 844})
                    page.goto(origin + "/#settings")
                    expect(page.get_by_role("heading", name="Ajustes")).to_be_visible()
                    page.get_by_label("Tema").select_option("dark")
                    page.get_by_label("Mostrar subtítulos", exact=False).check()
                    page.reload()
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.get_by_label("Mostrar subtítulos", exact=False)).to_be_checked()
                    page.get_by_role("link", name="Integraciones").press("Enter")
                    expect(page.locator("#integrations")).to_be_focused()
                    expect(page.get_by_label("Dirección local")).to_have_value(origin)
                    expect(page.locator("#integrations-monitors")).to_have_text("0 registros configurados.")
                    page.get_by_role("link", name="Historial").press("Enter")
                    page.get_by_role("button", name=video.name).click()
                    track = page.locator("#source-player track")
                    expect(track).to_have_attribute("srclang", "spa")
                    page.wait_for_function("""() => {
                        const player = document.querySelector('#source-player');
                        return player.readyState >= 2 && player.textTracks[0]?.cues?.length === 1;
                    }""")
                    page.eval_on_selector("#source-player", "player => { player.currentTime = 0.6 }")
                    page.wait_for_function("""() => document.querySelector('#source-player')
                        .textTracks[0].activeCues[0]?.text === 'Café verde'""")
                    page.eval_on_selector("#source-player", "player => { player.currentTime = 1.4 }")
                    page.wait_for_function("""() => document.querySelector('#source-player')
                        .textTracks[0].activeCues.length === 0""")

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_BROWSER") == "1", "requires Chrome and Playwright")
    def test_mp4_caption_clocks_and_seek_on_retained_jobs(self):
        from playwright.sync_api import expect, sync_playwright
        from codehunter.sdk import Client
        from tests.test_sdk import workspace

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            a, b = root / "a.srt", root / "b.srt"
            a.write_text("1\n00:00:00,400 --> 00:00:01,100\nCafé verde\n", encoding="utf-8")
            b.write_text("1\n00:00:00,750 --> 00:00:01,300\nAmber\n", encoding="utf-8")
            cases = {
                "zero": ("0", [(0.4, 1.1, "Café verde")]),
                "positive": ("2", [(2.4, 3.1, "Café verde")]),
                "negative": ("-0.25", [(0.15, 0.85, "Café verde")]),
                "edit-and-tracks": ("1.25", [(2.35, 3.05, "Café verde"), (3.1, 3.65, "Amber")]),
            }
            jobs = {}
            with workspace(root) as origin:
                client = Client(origin)
                for case, (offset, _) in cases.items():
                    source = root / f"{case}.mp4"
                    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=3"]
                    if case == "edit-and-tracks":
                        cmd += ["-itsoffset", "0.125", "-f", "lavfi", "-i", "sine=d=3",
                                "-itsoffset", "0.7", "-i", str(a), "-itsoffset", "1.1", "-i", str(b),
                                "-map", "0:v", "-map", "1:a", "-map", "2:s", "-map", "3:s", "-c:a", "aac"]
                    else:
                        cmd += ["-i", str(a)]
                    cmd += ["-c:v", "libx264", "-c:s", "mov_text", "-output_ts_offset", offset,
                            "-avoid_negative_ts", "disabled", "-use_editlist", "1", str(source)]
                    subprocess.run(cmd, check=True, capture_output=True)
                    self.assertIn(b"elst", source.read_bytes())
                    if case == "edit-and-tracks":
                        with av.open(str(source)) as edited, av.open(str(source), options={"ignore_editlist": "1"}) as raw:
                            video, audio = edited.streams.video[0], edited.streams.audio[0]
                            unedited = raw.streams.video[0]
                            self.assertLess(video.start_time * video.time_base, audio.start_time * audio.time_base)
                            self.assertNotEqual(video.start_time * video.time_base, unedited.start_time * unedited.time_base)
                    job = client.upload(source, modalities=["subtitles"],
                                        kind="intelligent", profile={"description": "Busca café"})
                    self.assertEqual(list(client.watch(job, interval=0.1, deadline_seconds=12))[-1]["state"], "done")
                    jobs[case] = job
            # The stored result has the Alpha 1 schema. Captions are an HTTP projection only.
            raw_results = {job: (root / "jobs" / job / "result.json").read_bytes() for job in jobs.values()}
            self.assertTrue(all(b"playback_caption_tracks" not in stored for stored in raw_results.values()))
            evidence = {image: image.read_bytes() for job in jobs.values()
                        for image in (root / "jobs" / job / "frames").glob("*.png")}
            self.assertTrue(evidence)
            edited = json.loads(raw_results[jobs["edit-and-tracks"]])
            self.assertEqual(edited["timeline_origin"], "5/4")
            self.assertEqual([cue["start_ms"] for cue in edited["multimodal"]["subtitles"]["cues"]], [1100, 1850])
            with workspace(root) as origin, sync_playwright() as pw:
                with pw.chromium.launch(channel="chrome") as browser:
                    page = browser.new_page(viewport={"width": 390, "height": 844})
                    page.goto(origin + "/#settings")
                    page.get_by_label("Mostrar subtítulos", exact=False).check()
                    for case, (_, intervals) in cases.items():
                        with self.subTest(case=case):
                            page.get_by_role("link", name="Historial").click()
                            page.get_by_role("button", name=f"{case}.mp4", exact=True).click()
                            player = page.locator("#source-player")
                            expect(player.locator("track")).to_have_count(len(intervals))
                            for index, (start, end, text) in enumerate(intervals):
                                player.evaluate("""(video, active) => {
                                    Array.from(video.textTracks).forEach((track, i) => {
                                        track.mode = i === active ? 'showing' : 'disabled';
                                    });
                                }""", index)
                                page.wait_for_function(
                                    """index => document.querySelector('#source-player')
                                        .textTracks[index]?.cues?.length === 1""", arg=index)
                                cue = player.evaluate("""(video, index) => {
                                    const cue = video.textTracks[index].cues[0];
                                    return [cue.startTime, cue.endTime, cue.text];
                                }""", index)
                                self.assertEqual(cue, [start, end, text])
                                middle = (start + end) / 2
                                for instant, expected in ((start - 0.05, ""), (middle, text), (end + 0.1, ""), (middle, text)):
                                    player.evaluate("(video, instant) => { video.currentTime = instant; }", instant)
                                    page.wait_for_function("""([index, instant, text]) => {
                                        const video = document.querySelector('#source-player');
                                        return !video.seeking && video.readyState >= 2 &&
                                            Math.abs(video.currentTime - instant) < .02 &&
                                            (video.textTracks[index].activeCues[0]?.text || '') === text;
                                    }""", arg=[index, instant, expected])
                            if case == "positive":
                                marker = page.locator("#timeline button").first
                                marker.press("Enter")
                                page.wait_for_function("""() => {
                                    const video = document.querySelector('#source-player');
                                    return !video.seeking && Math.abs(video.currentTime - 2) < .02;
                                }""")
                            stored = root / "jobs" / jobs[case] / "result.json"
                            self.assertEqual(stored.read_bytes(), raw_results[jobs[case]])
            self.assertEqual({image: image.read_bytes() for image in evidence}, evidence)

    def test_existing_workspace_lock_blocks_second_writer_and_reopens(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            lock_path = directory / ".lock"
            lock_path.write_bytes(b"legacy")
            first = Jobs(directory)
            try:
                with self.assertRaisesRegex(ValueError, "Otra instancia"):
                    Jobs(directory)
            finally:
                first.shutdown()
            second = Jobs(directory)
            second.shutdown()
            self.assertEqual(lock_path.read_bytes(), b"legacy")

    @unittest.skipUnless(os.environ.get("CODEHUNTER_TEST_NATIVE_PADDLE") == "1", "requires the optional PaddleOCR models")
    def test_real_paddle_through_workspace_preserves_pts_and_png(self):
        from codehunter.sdk import Client

        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            video = root / "eight-frames.mp4"
            short_video(video)
            options = {"kind": "pattern", "pattern": "K7DX-83QP|VX4P-67HT", "engines": "paddle"}
            reference = scan(video, root / "reference", settings(options))
            with native_workspace(root) as origin:
                with urlopen(origin, timeout=8) as home:
                    self.assertIn(b"CodeHunter", home.read())
                with urlopen(origin + "/ui.js", timeout=8) as script:
                    self.assertEqual(script.status, 200)
                client = Client(origin)
                job = client.upload(video, **options)
                observed = list(client.watch(job, interval=0.25, deadline_seconds=180))[-1]
                self.assertEqual(observed["state"], "done", observed)
                result = client.get_results(job)
                self.assertEqual((result["decoded"], result["analyzed"]), (8, 8))
                self.assertEqual([row["text"] for row in result["detections"]], ["K7DX-83QP", "VX4P-67HT"])
                hashes = {}
                for actual, expected in zip(result["detections"], reference["detections"], strict=True):
                    for field in ("text", "pts", "time_base", "timestamp_ms", "image"):
                        self.assertEqual(actual[field], expected[field], field)
                    png = client.get_evidence(job, actual["image"])
                    self.assertEqual(png, (root / "reference" / "frames" / actual["image"]).read_bytes())
                    hashes[actual["image"]] = hashlib.sha256(png).hexdigest()
                browser = (browser_workspace(origin, video, result, hashes)
                           if os.environ.get("CODEHUNTER_TEST_NATIVE_BROWSER") == "1" else None)
            print(json.dumps({"platform": platform.platform(), "engine": "paddle", "frames": 8,
                              "detections": len(result["detections"]), "png_sha256": hashes, "browser": browser}))
