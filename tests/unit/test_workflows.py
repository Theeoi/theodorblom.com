import os
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("mode", "attempts", "expected_status"),
    [("retry", 2, 0), ("fail", 10, 1)],
)
def test_readiness_check_retries_and_fails(
    pytestconfig: pytest.Config,
    tmp_path: Path,
    mode: str,
    attempts: int,
    expected_status: int,
) -> None:
    bash: str | None = shutil.which("bash")
    assert bash is not None
    script = pytestconfig.rootpath / "scripts/check-readiness.sh"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    attempt_log = tmp_path / "attempts"

    # Mock curl and sleep commands
    curl = bin_dir / "curl"
    _ = curl.write_text(
        """
        #!/bin/bash
        if [[ "$MODE" == retry && -s "$ATTEMPTS" ]]; then
            printf '200'
        else
            printf '302'
        fi
        printf x >> "$ATTEMPTS"
        """
    )
    curl.chmod(0o755)
    sleep = bin_dir / "sleep"
    _ = sleep.write_text(
        """
        #!/bin/bash
        exit 0
        """
    )
    sleep.chmod(0o755)

    # Run the check-readiness script with mocked commands
    result = subprocess.run(
        [bash, str(script), "http://127.0.0.1:8000/readyz", "local", "a" * 40],
        env={
            "PATH": f"{bin_dir}:{os.defpath}",
            "ATTEMPTS": str(attempt_log),
            "MODE": mode,
        },
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )

    assert result.returncode == expected_status
    assert len(attempt_log.read_text()) == attempts
