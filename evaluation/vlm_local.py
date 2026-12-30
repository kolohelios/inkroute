"""Opt-in local llama.cpp backend for the fixed synthetic VLM pilot only."""

from hashlib import file_digest, sha256
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from consumer.host import invoke


# llama.cpp b13842 macos-arm64 and Qwen/Qwen3-VL-2B-Instruct-GGUF
# revision 52d6c8ffea26cc873ac5ad116f8631268d7eb503. No runtime discovery.
_PINS = (
    ("llama-b13842/llama-mtmd-cli", "898cec02aa3497fcbdf7a490ee8a9abd71ca1a62fdc60a002c2f68bc826b2324"),
    ("Qwen3VL-2B-Instruct-Q4_K_M.gguf", "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae"),
    ("mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf", "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82"),
)
_OPTIONS = ("--offline", "-c", "4096", "--image-max-tokens", "1280", "-n", "512", "--temp", "0",
            "--seed", "1", "--no-warmup", "--jinja")
_PROFILE = "(version 1)(allow default)(deny network*)(deny process-fork)"


class Qwen:
    def __init__(self, root, *, transcribe=False):
        if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
            raise ValueError("requires Apple Silicon macOS")
        self.paths = [root.resolve(strict=True) / name for name, _ in _PINS]
        self.grammar = Path(__file__).with_name("vlm.gbnf").read_text(encoding="utf-8")
        self.metadata = dict(model="Qwen3-VL-2B-Instruct", sha256=dict(_PINS), options=_OPTIONS,
                             grammar_sha256=sha256(self.grammar.encode()).hexdigest())
        if transcribe:
            self.text_grammar = Path(__file__).with_name("vlm_text.gbnf").read_text(encoding="utf-8")
            self.metadata["text_grammar_sha256"] = sha256(self.text_grammar.encode()).hexdigest()
        self.verify()

    def verify(self):
        for path, (_, expected) in zip(self.paths, _PINS, strict=True):
            if path.is_symlink() or not path.is_file():
                raise ValueError("missing artifact")
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError("changed artifact")

    def predict(self, png, prompt, timeout):
        return self._generate(png, prompt, timeout, self.grammar)

    def predict_text(self, png, prompt, timeout):
        return self._generate(png, prompt, timeout, self.text_grammar)

    def _generate(self, png, prompt, timeout, grammar):
        cli, model, projector = self.paths
        with TemporaryDirectory(prefix="inkroute-vlm-") as directory:
            image = Path(directory) / "input.png"
            image.write_bytes(png)
            argv = ["/usr/bin/sandbox-exec", "-p", _PROFILE, cli, "-m", model, "--mmproj", projector,
                    "--image", image, "-p", prompt, *_OPTIONS, "--grammar", grammar]
            return invoke(argv, b"", 16_384, timeout=timeout)
