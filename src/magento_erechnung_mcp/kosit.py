"""Optional local validation with the official KoSIT validator (XRechnung configuration)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError, parse

NS = {
    "r": "http://www.xoev.de/de/validator/varl/1",
    "s": "http://www.xoev.de/de/validator/framework/1/scenarios",
}


def available(home: str) -> bool:
    base = Path(home) if home else None
    java = which(os.getenv("KOSIT_JAVA", "java"))
    return bool(base and java and all((base / f).is_file() for f in ("validator.jar", "scenarios.xml")))


def validate(xml: bytes, home: str) -> dict:
    if not available(home):
        return {
            "status": "unavailable",
            "reason": "Set KOSIT_HOME to an installed KoSIT validator and install Java.",
        }
    base = Path(home).resolve()
    java = which(os.getenv("KOSIT_JAVA", "java"))
    with TemporaryDirectory() as work:
        source = Path(work) / "input.xml"
        source.write_bytes(xml)
        command = [
            str(java), "-Xmx384m", "-Djava.awt.headless=true", "-jar", str(base / "validator.jar"),
            "-s", str(base / "scenarios.xml"), "-r", str(base), "-o", work, str(source),
        ]  # fmt: skip
        try:
            job = subprocess.run(
                command,
                cwd=work,
                timeout=90,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            root = parse(Path(work) / "input-report.xml").getroot()
        except (OSError, ParseError, subprocess.TimeoutExpired):
            return {"status": "error", "reason": "The validator did not produce a readable report."}
    scenario = root.findtext("r:scenarioMatched/s:scenario/s:name", "", NS)
    rejected = root.find("r:assessment/r:reject", NS) is not None
    accepted = root.find("r:assessment/r:accept", NS) is not None
    status = (
        "rejected" if rejected else ("accepted" if accepted and job.returncode == 0 and scenario else "error")
    )
    messages = root.findall(".//r:validationStepResult/r:message", NS)
    return {
        "status": status,
        "scenario": scenario,
        "message_count": len(messages),
        "messages": [
            {
                "code": m.get("code"),
                "level": m.get("level"),
                "text": " ".join("".join(m.itertext()).split())[:400],
            }
            for m in messages[:25]
        ],
    }
