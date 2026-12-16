"""Exercise the custom Gitleaks rule without saving a credential-shaped fixture."""
import hashlib
import subprocess
import sys


def verify(binary):
    digest = hashlib.sha256(b"aperture synthetic scanner fixture").hexdigest()
    for prefix, expected in (("sk-gw-", 42), ("v1-", 0)):
        result = subprocess.run(
            [binary, "stdin", "--config=.gitleaks.toml", "--no-banner",
             "--enable-rule=aperture-virtual-key", "--redact=100", "--exit-code=42"],
            input=prefix + digest + "\n", text=True, capture_output=True,
        )
        if result.returncode != expected:
            raise SystemExit(f"Virtual key detector self-test failed (exit {result.returncode})")
        if digest in result.stdout or digest in result.stderr:
            raise SystemExit("Scanner output included the test value")
    print("Synthetic virtual key detected and lookup identifier accepted")


if __name__ == "__main__":
    verify(sys.argv[1])
