"""Portable LaTeX PDF compiler (Tectonic / pdflatex) with automatic master assembly."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from bookforge.config import get_templates_dir


def _candidate_paths(env_var: str, exe_name: str, extra_rel: list[Path]) -> list[Path]:
    candidates: list[Path] = []
    env_val = os.environ.get(env_var)
    if env_val:
        candidates.append(Path(env_val))
    which_val = shutil.which(exe_name) or shutil.which(f"{exe_name}.exe")
    if which_val:
        candidates.append(Path(which_val))
    candidates.extend(extra_rel)
    return candidates


def find_latex_engine(*, prefer_tectonic: bool = True) -> tuple[str, Path]:
    """Locate `tectonic` or `pdflatex` without hardcoded user-specific paths."""
    home = Path.home()
    local_app = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else None

    tectonic_extras: list[Path] = [
        home / ".local" / "bin" / ("tectonic.exe" if os.name == "nt" else "tectonic"),
        home / ".cargo" / "bin" / ("tectonic.exe" if os.name == "nt" else "tectonic"),
    ]
    pdflatex_extras: list[Path] = []
    if os.name == "nt":
        if local_app:
            pdflatex_extras.append(local_app / "Programs" / "MiKTeX" / "miktex" / "bin" / "x64" / "pdflatex.exe")
        pdflatex_extras.append(Path(r"C:\Program Files\MiKTeX\miktex\bin\x64\pdflatex.exe"))

    groups = (
        [("tectonic", _candidate_paths("BOOKFORGE_TECTONIC", "tectonic", tectonic_extras)),
         ("pdflatex", _candidate_paths("BOOKFORGE_PDFLATEX", "pdflatex", pdflatex_extras))]
        if prefer_tectonic
        else [("pdflatex", _candidate_paths("BOOKFORGE_PDFLATEX", "pdflatex", pdflatex_extras)),
              ("tectonic", _candidate_paths("BOOKFORGE_TECTONIC", "tectonic", tectonic_extras))]
    )

    for eng_name, paths in groups:
        for cand in paths:
            if cand.is_file():
                return eng_name, cand.resolve()

    raise FileNotFoundError(
        "No LaTeX engine (tectonic or pdflatex) found. Install Tectonic/MiKTeX/TeXLive "
        "or set BOOKFORGE_TECTONIC / BOOKFORGE_PDFLATEX."
    )


def assemble_master_tex(
    template_path: Path,
    chapter_inputs: list[str],
    output_path: Path,
) -> Path:
    """Combine a canonical BookForge LaTeX template with ordered chapter inputs."""
    template_content = Path(template_path).read_text(encoding="utf-8")
    inputs_block = "\n".join(f"\\input{{{c}}}" for c in chapter_inputs)

    if "__CHAPTER_INPUTS__" in template_content:
        full_content = template_content.replace("__CHAPTER_INPUTS__", inputs_block)
    else:
        marker = r"\begin{document}"
        idx = template_content.find(marker)
        if idx == -1:
            raise ValueError(f"Could not locate {marker} in {template_path}")
        preamble = template_content[: idx + len(marker)]
        full_content = f"{preamble}\n\n{inputs_block}\n\n\\end{{document}}\n"

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(full_content, encoding="utf-8")
    return output_path


def _is_miktex(executable: Path) -> bool:
    return "miktex" in str(executable).lower()


def _latex_env(root_dir: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    tex_tpl_dir = str(get_templates_dir(root_dir) / "latex")
    existing = env.get("TEXINPUTS", "")
    # Trailing separator preserves default system TEXINPUTS search paths.
    env["TEXINPUTS"] = f"{tex_tpl_dir}{os.pathsep}{existing}" if existing else f"{tex_tpl_dir}{os.pathsep}"
    return env


def compile_latex(
    tex_file: Path,
    output_pdf: Path,
    *,
    work_dir: Path | None = None,
    engine: str | None = None,
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Compile a LaTeX `.tex` master file into `output_pdf`."""
    tex_file = Path(tex_file).resolve()
    output_pdf = Path(output_pdf).resolve()
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    wd = Path(work_dir).resolve() if work_dir is not None else tex_file.parent
    wd.mkdir(parents=True, exist_ok=True)

    eng_name, eng_bin = find_latex_engine(prefer_tectonic=(engine != "pdflatex"))
    env = _latex_env(root_dir)

    if eng_name == "tectonic":
        cmd = [str(eng_bin), "-X", "compile", str(tex_file), "--outdir", str(wd)]
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(wd),
            env=env,
            check=False,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout)[-2000:]
            raise RuntimeError(f"Tectonic compilation failed (code {res.returncode}):\n{err}")
    else:
        base_cmd = [str(eng_bin), "-interaction=nonstopmode"]
        if _is_miktex(eng_bin):
            base_cmd.append("--enable-installer")
        base_cmd.extend([f"-output-directory={wd}", str(tex_file)])
        for pass_num in (1, 2):
            res = subprocess.run(
                base_cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(wd),
                env=env,
                check=False,
            )
            if res.returncode != 0 and pass_num == 2:
                err = (res.stdout or res.stderr)[-2000:]
                raise RuntimeError(f"pdflatex failed on pass {pass_num} (code {res.returncode}):\n{err}")

    gen_pdf = wd / f"{tex_file.stem}.pdf"
    if not gen_pdf.is_file():
        raise RuntimeError(f"LaTeX compiler reported success but PDF was not created: {gen_pdf}")
    if gen_pdf != output_pdf:
        shutil.copy2(gen_pdf, output_pdf)

    return {
        "ok": True,
        "engine": eng_name,
        "output": str(output_pdf),
        "size_bytes": output_pdf.stat().st_size,
    }


def compile_latex_target(
    book_dir: Path,
    target: str,
    output_pdf: Path,
    *,
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Compile a LaTeX book target, auto-assembling master .tex from templates if needed."""
    book_dir = Path(book_dir).resolve()
    source_dir = book_dir / "source"
    target_map = {
        "screen": ("book-screen.tex", "template-screen.tex"),
        "print": ("book-print-a4.tex", "template-print-a4.tex"),
        "kindle": ("book-kindle.tex", "template-kindle.tex"),
    }
    if target not in target_map:
        raise ValueError(f"Unknown LaTeX target {target!r}")

    master_name, template_name = target_map[target]
    master_tex = source_dir / master_name
    tmp_master: Path | None = None

    if not master_tex.is_file():
        chapters_dir = source_dir / "chapters"
        chap_files = sorted(chapters_dir.glob("*.tex")) if chapters_dir.is_dir() else []
        if not chap_files:
            raise FileNotFoundError(f"No {master_name} or source/chapters/*.tex found in {source_dir}")
        tpl_path = get_templates_dir(root_dir) / "latex" / template_name
        chapter_inputs = [f"chapters/{c.stem}" for c in chap_files]
        tmp_master = source_dir / f"_bf_build_{target}.tex"
        assemble_master_tex(tpl_path, chapter_inputs, tmp_master)
        compile_target = tmp_master
    else:
        compile_target = master_tex

    try:
        result = compile_latex(compile_target, output_pdf, work_dir=source_dir, root_dir=root_dir)
        result["target"] = target
        return result
    finally:
        if tmp_master is not None:
            tmp_master.unlink(missing_ok=True)
