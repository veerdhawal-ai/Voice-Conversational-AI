"""Run aiewf-eval's own judge against Claude Opus 5.5 on Amazon Bedrock.

Usage (from "PipeCat Benchmarks/"):
    python3 judge_on_bedrock.py <run dir relative to aiewf-eval/> [extra judge args...]

Why a wrapper:
- The judge calls Claude through the Claude Agent SDK, which runs the bundled Claude Code CLI.
  CLAUDE_CODE_USE_BEDROCK=1 sends those calls to Bedrock instead of the Anthropic API.
- The judge builds its options with setting_sources=[], so Claude Code ignores ~/.claude/settings.json,
  including its awsCredentialExport. This wrapper runs that same export command and passes the
  credentials to the judge process through its environment. They are never printed or written to disk.
- The judge exits at startup when ANTHROPIC_API_KEY is unset. A placeholder value gets past that check;
  with Bedrock enabled, no Anthropic API call is made.
- The judge model stays at the repo default (claude-opus-5-5) so the repo keeps effort=medium and
  adaptive thinking. Claude Code maps that name to the Bedrock model.
- SSL_CERT_FILE points at certifi's CA bundle so the automatic turn-taking analysis can download Silero VAD
  (the python.org Python build has no CA bundle of its own).
- Because the judge skips user settings, Claude Code would map claude-opus-5-5 to the us.* inference profile,
  which this account's role cannot invoke. The bootstrap below passes one setting through the SDK's own
  `settings` option: modelOverrides claude-opus-5-5 -> global.anthropic.claude-opus-5-5, the same mapping as
  ~/.claude/settings.json. Prompts, effort, thinking and scoring are untouched.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

CRED_EXPORT = ["/Users/pveer/.toolbox/bin/claude", "default-credential-export"]
HERE = Path(__file__).resolve().parent
REPO = HERE / "aiewf-eval"


def claude_code_credentials() -> dict:
    out = subprocess.run(CRED_EXPORT, capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        sys.exit(f"credential export failed: {out.stderr.strip()[:300]}")
    data = json.loads(out.stdout)
    creds = data.get("Credentials", data)
    return {
        "AWS_ACCESS_KEY_ID": creds["AccessKeyId"],
        "AWS_SECRET_ACCESS_KEY": creds["SecretAccessKey"],
        "AWS_SESSION_TOKEN": creds.get("SessionToken", ""),
    }


def main() -> int:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "AWS_PROFILE")}
    env.update(claude_code_credentials())
    env.update({
        "CLAUDE_CODE_USE_BEDROCK": "1",
        # Same region as ~/.claude/settings.json; the Claude Code role is not allowed to invoke from us-east-1.
        "AWS_REGION": "us-west-2",
        "ANTHROPIC_API_KEY": "placeholder-not-used-with-bedrock",
        "SSL_CERT_FILE": str(REPO / ".venv/lib/python3.13/site-packages/certifi/cacert.pem"),
    })
    cmd = ["uv", "run", "python", "-c", BOOTSTRAP, "judge", *sys.argv[1:]]
    return subprocess.run(cmd, cwd=REPO, env=env).returncode


# Runs inside the aiewf-eval environment: route the judge model to the global Bedrock profile, then hand
# control to the repo's own CLI exactly as `uv run multi-turn-eval judge ...` would.
BOOTSTRAP = r'''
import json, sys
import multi_turn_eval.judging.claude_judge as cj
_Options = cj.ClaudeAgentOptions
_SETTINGS = json.dumps({"modelOverrides": {"claude-opus-5-5": "global.anthropic.claude-opus-5-5"}})
def _options(*args, **kwargs):
    kwargs.setdefault("settings", _SETTINGS)
    return _Options(*args, **kwargs)
cj.ClaudeAgentOptions = _options
from multi_turn_eval.cli import main
sys.argv = ["multi-turn-eval", *sys.argv[1:]]
sys.exit(main())
'''


if __name__ == "__main__":
    sys.exit(main())
