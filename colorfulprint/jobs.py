import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .color import Recipe, load_image, render_device, render_preview
from .i18n import tr
from .layout import PrintSettings
from .profiles import ColorError, srgb


class Cancelled(Exception):
    pass


Progress = Callable[[int, int, str], None]


@dataclass
class ExportResult:
    written: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    cancelled: bool = False


def _publish_proof(image, directory: Path, stem: str) -> Path:
    # Reserve the name exclusively even when another export runs in this directory.
    with NamedTemporaryFile(dir=directory, prefix=".colorfulprint-", suffix=".tmp", delete=False) as handle:
        tmp = Path(handle.name)
    try:
        image.save(tmp, format="PNG", icc_profile=srgb().data)
        index = 1
        while True:
            suffix = "" if index == 1 else f"-{index}"
            target = directory / f"{stem}-proof{suffix}.png"
            try:
                target.open("xb").close()
            except FileExistsError:
                index += 1
                continue
            try:
                os.replace(tmp, target)
            except OSError:
                target.unlink(missing_ok=True)
                raise
            return target
    finally:
        tmp.unlink(missing_ok=True)


def export_proofs(paths: list[Path], recipe: Recipe, directory: Path, progress: Progress) -> ExportResult:
    recipe.output()
    result = ExportResult()
    try:
        for idx, path in enumerate(paths):
            progress(idx, len(paths), tr("正在校样 {name}", name=path.name))
            try:
                source = load_image(path, recipe.fallback)
                proof = render_preview(source, recipe, srgb(), True)
                result.written.append(_publish_proof(proof, directory, path.stem))
            except Exception as exc:
                result.errors.append(f"{path.name} — {exc}")
    except Cancelled:
        result.cancelled = True
    return result


def print_batch(paths: list[Path], recipe: Recipe, printer, settings: PrintSettings,
                progress: Progress, output_file: Path | None = None) -> str:
    output_mode = recipe.output().mode
    raster_format = printer.raster_formats.get(output_mode)
    if not raster_format:
        raise ColorError(tr("此打印后端未接入 {output_mode} 设备输出。该配置可用于软打样和校样导出。", output_mode=output_mode))
    if not paths or settings.copies < 1:
        raise ValueError(tr("请选择至少一张图像和一份副本。"))
    settings.check_count(len(paths))
    if output_file and any(path.resolve() == output_file.resolve() for path in paths):
        raise ValueError(tr("打印输出文件与源图像同名，请选择另一个输出文件。"))
    # Complete all source reads and ICC conversions before opening a spool job.
    with TemporaryDirectory(prefix="colorfulprint-") as folder:
        rasters = []
        for index, path in enumerate(paths):
            progress(index, len(paths), tr("准备打印数据 · {name}", name=path.name))
            raster = Path(folder) / f"{index}.{raster_format}"
            try:
                source = load_image(path, recipe.fallback)
                render_device(source, recipe).save(raster)
            except Exception as exc:
                raise ColorError(f"{path.name} — {exc}") from exc
            rasters.append(raster)
        progress(0, len(paths), tr("正在提交打印任务"))
        return printer.submit(rasters, settings, progress, output_file)
