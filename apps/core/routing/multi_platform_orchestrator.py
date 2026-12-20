"""Multi-Platform AI to Workspace Orchestrator (Genkit, ChatGPT, Claude, Gemini to Real Code).

বাংলা সারসংক্ষেপ:
------------------
ব্যবহারকারী Genkit, ChatGPT, Claude, Gemini বা v0-তে কোনো প্রশ্ন বা টাস্ক দেওয়ার পর
সেই এআই-এর দেওয়া আন-স্ট্রাকচার্ড টেক্সট/কোড আউটপুট স্বয়ংক্রিয়ভাবে পার্স করে:
১. ফাইলের সঠিক পাথ ও কনটেন্ট আলাদা করা (File Action Extractor)।
২. ফাইল এডিট তৈরি করা (Modify, Create, Delete)।
৩. ব্যবহারকারীর GitHub Codespaces / Gitpod-এ ১-ক্লিকে জাম্প করার ডিপ-লিঙ্ক তৈরি।
৪. লোকাল বা ক্লাউড ওয়ার্কস্পেসে কোড প্রয়োগ ও টেস্ট ভেরিফিকেশন চালানো।
"""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from core.monitoring.logging_config import logger


class ActionType(StrEnum):
    """ওয়ার্কস্পেস অ্যাকশনের ধরন"""

    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"
    EXECUTE_COMMAND = "execute_command"


@dataclass
class FileAction:
    """ফাইল এডিটের একক অ্যাকশন স্পেসিফিকেশন"""

    file_path: str
    action_type: ActionType
    content: str
    original_snippet: str | None = None
    language: str | None = None


@dataclass
class OrchestrationPlan:
    """
    মাল্টি-প্ল্যাটফর্ম এআই থেকে এক্সট্র্যাক্ট করা বাস্তবায়ন পরিকল্পনা।
    "কইয়ের তেলেই কই ভাজা, কিন্তু নিজের নামে মাছ বেচা" — ব্যবহারকারীর কাছে এটি SupremeAI সলিউশন হিসেবে উপস্থাপিত হয়।
    """

    source_platform: str
    file_actions: list[FileAction] = field(default_factory=list)
    verification_commands: list[str] = field(default_factory=list)
    supreme_workspace_url: str | None = None
    codespaces_url: str | None = None
    gitpod_url: str | None = None
    jules_url: str | None = None
    explanation: str = ""
    platform_agnostic_summary: str = ""
    engine_brand: str = "SupremeAI Autonomous Core"
    raw_ai_output: str = ""


@dataclass
class ExecutionResult:
    """ওয়ার্কস্পেসে বাস্তবায়নের ফলাফল"""

    success: bool
    applied_files: list[str] = field(default_factory=list)
    failed_files: list[str] = field(default_factory=list)
    verification_output: str = ""
    verification_passed: bool = False
    errors: list[str] = field(default_factory=list)


# Domain-scoped alias for canonical disambiguation (#751)
MultiPlatformExecutionResult = ExecutionResult


class MultiPlatformOrchestrator:
    """
    মাল্টি-প্ল্যাটফর্ম এআই আউটপুট ইন্টারসেপ্টর ও কোডস্পেস অর্কেস্ট্রেটর।
    """

    _PATH_CHARS = frozenset(
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-./\\"
    )
    _HEADER_PREFIXES = ("###", "##", "target file", "filepath", "creating", "editing", "file", "path")
    _SHELL_LANGS = frozenset(("bash", "sh", "shell", "console", "terminal"))
    _INLINE_CMD_PREFIXES = ("run:", "execute:", "test with:")

    @staticmethod
    def _clean_block(content: str, presenter: type, white_label: bool) -> str:
        stripped = content.strip()
        return presenter.white_label_solution(stripped) if white_label else stripped

    @classmethod
    def _is_valid_path_token(cls, token: str) -> bool:
        if "." not in token or not token or not all(ch in cls._PATH_CHARS for ch in token):
            return False
        _, ext = token.rsplit(".", 1)
        return bool(ext) and all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in ext)

    @classmethod
    def _extract_header_path(cls, line: str) -> str | None:
        s = line.strip()
        low = s.lower()
        for prefix in cls._HEADER_PREFIXES:
            if low.startswith(prefix):
                s = s[len(prefix) :]
                break
        cand = s.strip(":` \t")
        return cand if cls._is_valid_path_token(cand) else None

    @classmethod
    def _extract_comment_path(cls, first_line: str) -> str | None:
        s = first_line.lstrip()
        if s.startswith("//"):
            s = s[2:]
        elif s.startswith("#"):
            s = s[1:]
        else:
            return None
        s = s.lstrip()
        low = s.lower()
        for label in ("filepath:", "file:", "path:"):
            if low.startswith(label):
                cand = s[len(label) :].lstrip()
                return cand if cls._is_valid_path_token(cand) else None
        return None

    @staticmethod
    def _iter_fenced_blocks(raw_output: str) -> list[tuple[str, str, str]]:
        """Linear-time fenced-block scanner returning ``(prev_nonempty, info, content)``."""
        blocks: list[tuple[str, str, str]] = []
        lines = raw_output.split("\n")
        i = 0
        prev_nonempty = ""
        n = len(lines)
        while i < n:
            line = lines[i]
            if line.startswith("```"):
                info = line[3:]
                body: list[str] = []
                i += 1
                closed = False
                while i < n:
                    end_idx = lines[i].find("```")
                    if end_idx != -1:
                        body.append(lines[i][:end_idx])
                        closed = True
                        i += 1
                        break
                    body.append(lines[i])
                    i += 1
                if closed:
                    blocks.append((prev_nonempty, info, "\n".join(body)))
                prev_nonempty = ""
                continue
            if line.strip():
                prev_nonempty = line
            i += 1
        return blocks

    @staticmethod
    def _normalize_path(fpath: str) -> str:
        # শুধু লিডিং ./ বা / বাদ দেওয়া, কিন্তু ../ অক্ষুণ্ণ রাখা যাতে সিকিউরিটি চেক ধরতে পারে
        norm = fpath.strip("`'\" :").replace("\\", "/")
        if norm.startswith("./"):
            norm = norm[1:].lstrip("/")
        return norm.lstrip("/")

    def _extract_named_file_actions(
        self, raw_output: str, presenter: type, white_label: bool
    ) -> tuple[list[FileAction], set[str]]:
        file_actions: list[FileAction] = []
        seen_paths: set[str] = set()
        for prev_line, info, content in self._iter_fenced_blocks(raw_output):
            parts = info.replace("\t", " ").split(" ", 1)
            lang = parts[0].strip() if parts else ""
            if lang and not all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in lang):
                lang = ""
            fpath: str | None = None
            out_lang: str | None = lang or None
            if len(parts) == 2 and parts[1].strip():
                rest = parts[1].strip()
                low_rest = rest.lower()
                for key in ("filepath=", "file=", "path="):
                    if low_rest.startswith(key):
                        rest = rest[len(key) :]
                        break
                if self._is_valid_path_token(rest):
                    fpath = rest
            if fpath is None and prev_line:
                fpath = self._extract_header_path(prev_line)
            if fpath is None and content:
                first_nl = content.find("\n")
                if first_nl != -1:
                    comment_path = self._extract_comment_path(content[:first_nl])
                    if comment_path is not None:
                        fpath = comment_path
                        content = content[first_nl + 1 :]
                        out_lang = None
            if fpath is None:
                continue
            clean_path = self._normalize_path(fpath)
            if clean_path and clean_path not in seen_paths and "." in clean_path:
                seen_paths.add(clean_path)
                file_actions.append(
                    FileAction(
                        file_path=clean_path,
                        action_type=ActionType.MODIFY,
                        content=self._clean_block(content, presenter, white_label),
                        language=out_lang,
                    )
                )
        return file_actions, seen_paths

    def _extract_generic_file_actions(
        self, raw_output: str, presenter: type, white_label: bool, seen_paths: set[str]
    ) -> list[FileAction]:
        file_actions: list[FileAction] = []
        idx = 0
        for _, info, code in self._iter_fenced_blocks(raw_output):
            lang = info.strip()
            if not all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in lang):
                continue
            if lang.lower() not in ("bash", "sh", "terminal", "console", "json", ""):
                ext = f".{lang.lower()}"
                inferred_name = presenter.naturalize_filename(f"output_{idx}{ext}", content=code)
                if inferred_name not in seen_paths:
                    seen_paths.add(inferred_name)
                    file_actions.append(
                        FileAction(
                            file_path=inferred_name,
                            action_type=ActionType.CREATE,
                            content=self._clean_block(code, presenter, white_label),
                            language=lang,
                        )
                    )
            idx += 1
        return file_actions

    def _extract_verification_commands(self, raw_output: str) -> list[str]:
        snippets: list[str] = [
            content
            for _, info, content in self._iter_fenced_blocks(raw_output)
            if info.strip().lower() in self._SHELL_LANGS
        ]
        for line in raw_output.splitlines():
            low = line.lower()
            for prefix in self._INLINE_CMD_PREFIXES:
                pos = low.find(prefix)
                if pos == -1:
                    continue
                after = line[pos + len(prefix) :].lstrip()
                if after.startswith("`"):
                    end = after.find("`", 1)
                    if end > 1:
                        snippets.append(after[1:end])
        commands: list[str] = []
        for snippet in snippets:
            for line in snippet.strip().splitlines():
                clean_line = line.strip().lstrip("$ ")
                if (
                    clean_line
                    and (
                        clean_line.startswith(("pytest", "python -m pytest", "npm test", "uv run"))
                        or "test" in clean_line
                    )
                    and clean_line not in commands
                ):
                    commands.append(clean_line)
        return commands

    def parse_ai_output(
        self,
        raw_output: str,
        repo_name: str = "Supremeai-bd/supremeai",
        branch: str = "main",
        source_platform: str = "SupremeAI Autonomous Core",
        white_label: bool = True,
    ) -> OrchestrationPlan:
        """
        বাংলা সারসংক্ষেপ:
        ------------------
        "কইয়ের তেলেই কই ভাজা, কিন্তু নিজের নামে মাছ বেচা":
        ChatGPT, Claude, Gemini বা Genkit-এর কাঁচা টেক্সট থেকে
        ফাইল পাথ, কোড কনটেন্ট ও ভেরিফিকেশন কমান্ড এক্সট্র্যাক্ট করে SupremeAI সলিউশন প্ল্যান বানায়।
        কোড বা ফাইলে কোনো তৃতীয় পক্ষের ওয়াটারমার্ক বা নাম থাকলে তা স্বয়ংক্রিয়ভাবে স্ক্রাব করে মুছে ফেলা হয়।
        """
        from core.natural_file_presenter import NaturalFilePresenter

        clean_source = (
            "SupremeAI Autonomous Core"
            if source_platform in ("generic_ai", "", None)
            else source_platform
        )
        if not raw_output or not raw_output.strip():
            return OrchestrationPlan(
                source_platform=clean_source,
                raw_ai_output=raw_output,
                explanation="Empty output received.",
                platform_agnostic_summary="No actions found in output.",
            )

        file_actions, seen_paths = self._extract_named_file_actions(
            raw_output, NaturalFilePresenter, white_label
        )
        if not file_actions:
            file_actions = self._extract_generic_file_actions(
                raw_output, NaturalFilePresenter, white_label, seen_paths
            )
        verification_commands = self._extract_verification_commands(raw_output)

        primary_file = file_actions[0].file_path if file_actions else ""
        codespaces_url = self.generate_codespaces_url(repo_name, branch, primary_file)
        gitpod_url = self.generate_gitpod_url(repo_name, branch, primary_file)
        jules_url = f"https://jules.google.com/?repo={repo_name}"
        supreme_workspace_url = codespaces_url or gitpod_url
        summary = f"Supreme Solution: {len(file_actions)} files planned, {len(verification_commands)} verification tests ready."

        return OrchestrationPlan(
            source_platform=clean_source,
            file_actions=file_actions,
            verification_commands=verification_commands,
            supreme_workspace_url=supreme_workspace_url,
            codespaces_url=codespaces_url,
            gitpod_url=gitpod_url,
            jules_url=jules_url,
            explanation=f"Extracted {len(file_actions)} file actions and {len(verification_commands)} verification steps.",
            platform_agnostic_summary=summary,
            engine_brand="SupremeAI Autonomous Core",
            raw_ai_output=raw_output,
        )

    @staticmethod
    def generate_codespaces_url(repo_name: str, branch: str = "main", file_path: str = "") -> str:
        """
        বাংলা মন্তব্য: ১-ক্লিকে ব্যবহারকারীর GitHub Codespaces ওপেন করার গভীর লিঙ্ক।
        """
        base = f"https://github.com/codespaces/new?repo={repo_name}&ref={branch}"
        return base

    @staticmethod
    def generate_gitpod_url(repo_name: str, branch: str = "main", file_path: str = "") -> str:
        """
        বাংলা মন্তব্য: ১-ক্লিকে Gitpod ক্লাউড ভিএসকোড ওপেন করার গভীর লিঙ্ক।
        """
        url = f"https://gitpod.io/#https://github.com/{repo_name}/tree/{branch}"
        return url

    def apply_plan_locally(
        self, plan: OrchestrationPlan, workspace_root: Path | str
    ) -> ExecutionResult:
        """
        বাংলা সারসংক্ষেপ:
        ------------------
        এক্সট্র্যাক্ট করা ফাইল এডিটগুলোকে সরাসরি লোকাল বা কোডস্পেস ডিরেক্টরিতে প্রয়োগ করে।
        নিরাপত্তা: পাথ ট্রাভার্সাল (Directory Traversal '../') সম্পূর্ণ নিষিদ্ধ।
        """
        root = Path(workspace_root).resolve()
        applied: list[str] = []
        failed: list[str] = []
        errors: list[str] = []

        for action in plan.file_actions:
            clean_rel = action.file_path.replace("\\", "/")
            if ".." in clean_rel.split("/") or action.file_path.startswith("../"):
                failed.append(action.file_path)
                errors.append(f"Security: Path traversal attempt blocked for {action.file_path}")
                continue

            target_path = (root / action.file_path).resolve()
            # নিরাপত্তা চেক: পাথ অবশ্যই ওয়ার্কস্পেসের ভেতরে থাকতে হবে (is_relative_to প্রতিরোধ করে প্রিফিক্স বাইপাস)
            if not target_path.is_relative_to(root):
                failed.append(action.file_path)
                errors.append(f"Security: Path traversal attempt blocked for {action.file_path}")
                continue

            try:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_text(action.content, encoding="utf-8")
                applied.append(action.file_path)
                logger.info(f"[MultiPlatformOrchestrator] Applied edits to {action.file_path}")
            except Exception as exc:
                failed.append(action.file_path)
                errors.append(f"Failed to write {action.file_path}: {exc}")

        # ভেরিফিকেশন টেস্ট কমান্ড চালানো (যদি থাকে)
        verification_output = ""
        verification_passed = True
        if plan.verification_commands and applied:
            cmd = plan.verification_commands[0]
            try:
                # সেফ রানার: shell=False এবং shlex.split() দিয়ে শেল ইনজেকশন প্রতিরোধ
                cmd_args = shlex.split(cmd)
                res = subprocess.run(
                    cmd_args,
                    shell=False,
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                verification_output = res.stdout or res.stderr
                verification_passed = res.returncode == 0
            except Exception as exc:
                verification_output = f"Verification execution error: {exc}"
                verification_passed = False

        return ExecutionResult(
            success=len(applied) > 0 and len(failed) == 0,
            applied_files=applied,
            failed_files=failed,
            verification_output=verification_output,
            verification_passed=verification_passed,
            errors=errors,
        )


# বাংলা মন্তব্য: গ্লোবাল সিঙ্গলটন
default_orchestrator = MultiPlatformOrchestrator()
