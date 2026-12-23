"""Validate the packaged skill and its local Markdown links."""
from pathlib import Path
import re

root = Path(__file__).resolve().parents[1] / "skills" / "codex-builder"
skill = (root / "SKILL.md").read_text(encoding="utf-8-sig")
assert skill.startswith("---\nname: codex-builder\ndescription: "), "Invalid skill frontmatter"
assert "\n---\n" in skill[4:], "Unclosed frontmatter"
for document in [root / "SKILL.md", *root.glob("references/*.md")]:
    for target in re.findall(r"\]\(([^)]+)\)", document.read_text(encoding="utf-8-sig")):
        if "://" not in target and not target.startswith("#"):
            assert (document.parent / target.split("#")[0]).is_file(), f"Missing link in {document}: {target}"
for script in (root / "scripts").glob("*.py"):
    compile(script.read_text(encoding="utf-8-sig"), str(script), "exec")
print("Skill manifest, links and scripts validated.")
