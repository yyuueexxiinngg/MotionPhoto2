import ctypes
import errno
import exiftool
import json
import logging
import os
import re
import shutil
import stat
import struct
import sys
import uuid

from pathlib import Path
from typing import Dict, Any, Optional, Union

import constants as const


def extract_track_number(metadata: str) -> str:
    find = re.search(r"\s*<Track(\d+):StillImageTime>-1<", metadata)
    return find.group(1)


def extract_track_duration(track_number: str, metadata: str) -> str:
    find = re.search(rf"\s*<Track{track_number}:TrackDuration>(\d+\.?\d*)<", metadata)
    track_duration = find.group(1)
    if track_duration is None:
        return "-1"
    return str(round(float(track_duration) * 1000000))


def read_file(fpath: str) -> bytes:
    with open(fpath, "rb") as f:
        return f.read()


def enrich_fname(fpath: str, enrich: str) -> str:
    p = Path(fpath)
    fname = f"{p.stem}.{enrich}{p.suffix}"
    return os.path.join(p.parent, fname)

def is_motion_photo(fpath: str, et: exiftool.ExifToolHelper) -> bool:
    video_in_image = extract_video_from_image(fpath, et)

    # Check if the data received is actually a video file
    if video_in_image and  verify_video_in_image(video_in_image):
        return True
    return False

def verify_video_in_image(video_in_image: bytes) -> bool :
    if video_in_image and any([video_in_image.find(sig, 0, 15) != -1 for sig in const.VIDEO_SIGNATURE["VIDEO"]]):
        for sig in const.VIDEO_SIGNATURE["NOT_VIDEO"]:
            if video_in_image.find(sig, 0, 15) != -1:
                return False
        return True
    return False


def extract_video_from_image(fpath: str, et: exiftool.ExifToolHelper) -> bytes:
    # Check using GCamera headers
    video_in_image = et.execute("-b",
                                "-MotionPhotoVideo",
                                fpath,
                                raw_bytes=True)

    # If not then check using samsung headers
    if not video_in_image:
        video_in_image = et.execute("-b",
                                    "-EmbeddedVideoFile",
                                    fpath,
                                    raw_bytes=True)

    return video_in_image

def input_output_binary_compare(input_video: str, output_image: str) -> bool:
    if all((os.path.exists(input_video), os.path.exists(output_image))):
        try:
            with open(input_video, "rb") as i_vid:
                input_video_data = i_vid.read()
                with open(output_image, "rb") as o_img:
                    output_image_data = o_img.read()
                    if output_image_data.find(input_video_data) != -1:
                        return True
        except Exception as e:
            logging.getLogger(__name__).debug(f"Error during binary compare: {e}")
            pass
    return False

def load_defaults() -> Dict[str, Any]:
    scriptdir = Path(__file__).resolve().parent
    homefile = Path.home() / '.motionphoto2.json'
    candidates = [scriptdir / 'motionphoto2.json', homefile]
    for path in candidates:
        try:
            if path.exists():
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception:
            # ignore and try next location
            pass

    # defaults when no config is found
    return {
        'input_directory': '',
        'recursive': True,
        'exif_match': True,
        'incremental_mode': False,
        'copy_unmuxed': False,
        'output_directory': '',
        'delete_video': False,
        'overwrite': False,
        'keep_temp': False,
        'verbose': False,
        'input_image': '',
        'input_video': '',
        'output_file': '',
        'no_xmp': False,
    }

def save_defaults(defaults: Dict[str, Any]):
    logger = logging.getLogger(__name__)
    scriptdir = Path(__file__).resolve().parent
    target = scriptdir / 'motionphoto2.json'
    homefile = Path.home() / '.motionphoto2.json'

    print("Saving to " + str(target))

    try:
        # Try writing to script directory first
        with open(target, 'w', encoding='utf-8') as f:
            json.dump(defaults, f, indent=3)
        return
    except Exception as e:
        logger.warning("Could not write defaults to %s: %s", target, e)

    try:
        # Fallback to user home
        with open(homefile, 'w', encoding='utf-8') as f:
            json.dump(defaults, f, indent=3)
        logger.info("Defaults saved to %s", homefile)
    except Exception as e:
        logger.error("Could not save defaults to %s either: %s", homefile, e)

def find_existing_file_in_subdirs(main_output_dir: Path, relative_input_path: Path, expected_output_extension: Optional[str] = None) -> Optional[Path]:
    """
    在主输出目录的所有第一级子目录中，搜索具有给定相对路径的文件。
    这用于在增量模式下，检查文件是否在之前的任何一次运行中被处理过。

    Args:
        main_output_dir: 主输出目录
        relative_input_path: 相对于输入目录的文件相对路径 (例如 A/B/C.jpeg)
        expected_output_extension: 预期的输出文件扩展名 (例如 'heic')。如果提供，将使用此扩展名替换输入路径的扩展名。
                                   如果为 None，则使用 relative_input_path 的原始扩展名。

    Returns:
        如果找到文件，则返回其完整路径，否则返回 None。
    """
    if not main_output_dir or not main_output_dir.exists():
        return None

    file_stem = relative_input_path.stem
    file_parent = relative_input_path.parent

    # 根据期望的输出扩展名构建查找文件名
    if expected_output_extension:
        search_filename = Path(f"{file_stem}.{expected_output_extension.lower()}")
    else:
        search_filename = relative_input_path.name

    relative_search_path = file_parent / search_filename

    # 遍历主输出目录下的所有项目
    for subdir in main_output_dir.iterdir():
        # 确保它是一个目录 (也就是我们的时间戳目录)
        if subdir.is_dir():
            potential_path = subdir / relative_search_path
            if potential_path.exists():
                return potential_path
    return None


# ---------------------------------------------------------------------------
# macOS APFS clonefile 底层初始化
# ---------------------------------------------------------------------------
if sys.platform == "darwin":
    try:
        _libc = ctypes.CDLL(None, use_errno=True)
        _clonefile = _libc.clonefile
        _clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
        _clonefile.restype = ctypes.c_int
    except Exception:
        _clonefile = None
else:
    _clonefile = None


def _force_unlock(path: Path) -> None:
    """清除 macOS 锁定标志 (UF_IMMUTABLE / SF_IMMUTABLE) 及 Windows/POSIX 只读保护。
    对软链接操作时使用 follow_symlinks=False，防止穿透修改链接目标或因断链报错。
    """
    if not path.is_symlink() and not path.exists():
        return

    # 1. macOS 专属标志清除
    if sys.platform == "darwin" and hasattr(os, "chflags"):
        try:
            st = path.lstat()
            flags = getattr(st, "st_flags", 0)
            immutable_mask = getattr(stat, "UF_IMMUTABLE", 0x2) | getattr(stat, "SF_IMMUTABLE", 0x20000)
            if flags & immutable_mask:
                try:
                    os.chflags(path, flags & ~immutable_mask, follow_symlinks=False)
                except (TypeError, NotImplementedError):
                    os.chflags(path, flags & ~immutable_mask)
        except OSError:
            pass

    # 2. 全平台只读属性清除
    try:
        cur_mode = path.lstat().st_mode
        new_mode = cur_mode | stat.S_IWUSR | stat.S_IWRITE
        try:
            os.chmod(path, new_mode, follow_symlinks=False)
        except (TypeError, NotImplementedError):
            os.chmod(path, new_mode)
    except OSError:
        pass


def _is_same_entity(src: Path, dest: Path, follow_symlinks: bool) -> bool:
    """严格判断两路径是否指向物理上的同一个实体"""
    try:
        if follow_symlinks:
            return os.path.samefile(src, dest)
        else:
            s1 = src.lstat()
            s2 = dest.lstat()
            # 避免在 FAT32 等没有 inode 的文件系统上 (st_ino=0) 产生同名误判
            if s1.st_ino != 0 and s2.st_ino != 0:
                return os.path.samestat(s1, s2)
            return src.absolute() == dest.absolute()
    except OSError:
        return False


def copy_or_clone(
    src: Union[str, Path],
    dest: Union[str, Path],
    *,
    overwrite: bool = True,
    follow_symlinks: bool = True
) -> Path:
    """工业级安全文件克隆与复制：
    - macOS APFS: 优先使用系统 clonefile 实现写时复制 CoW 克隆 (0 空间消耗)
    - 全平台安全: 采用同目录临时文件 + os.replace 原子替换，中途崩溃绝不破坏原目标
    - 严密拦截: 同文件自毁、目录误传、软链接穿透与系统级锁定属性
    """
    src_path = Path(src)
    dest_path = Path(dest)

    # 1. 检查源文件存在性与类型
    try:
        src_st = src_path.lstat()
    except FileNotFoundError:
        raise FileNotFoundError(f"Source file does not exist: {src_path}") from None

    src_is_link = stat.S_ISLNK(src_st.st_mode)

    # 拦截源文件为目录的情况（统一文件复制行为）
    if stat.S_ISDIR(src_st.st_mode) if not (src_is_link and follow_symlinks) else src_path.is_dir():
        raise IsADirectoryError(f"Source is a directory, not a regular file: {src_path}")

    # 如果要求跟随软链接，但目标实体不存在（断链）
    if src_is_link and follow_symlinks and not src_path.exists():
        raise FileNotFoundError(f"Source symlink is broken: {src_path}")

    # 2. 目标若为目录（包含已存在目录或以路径分隔符结尾表明目录意图），补齐源文件名
    is_dest_dir = dest_path.is_dir() or (isinstance(dest, str) and dest.endswith(("/", "\\", os.sep)))
    if is_dest_dir:
        dest_path.mkdir(parents=True, exist_ok=True)
        dest_path = dest_path / src_path.name

    # 3. 确保目标父目录有效
    dest_parent = dest_path.parent
    try:
        dest_parent.mkdir(parents=True, exist_ok=True)
    except FileExistsError as e:
        raise NotADirectoryError(f"Destination parent component is not a directory: {dest_parent}") from e

    # 4. 校验目标冲突与同文件防自毁
    dest_exists = dest_path.is_symlink() or dest_path.exists()
    if dest_exists:
        if dest_path.is_dir():
            raise IsADirectoryError(f"Destination path is an existing directory: {dest_path}")

        if _is_same_entity(src_path, dest_path, follow_symlinks):
            raise shutil.SameFileError(f"'{src_path}' and '{dest_path}' are the same file")

        if not overwrite:
            raise FileExistsError(f"Destination file already exists: {dest_path}")

    # 5. 不跟随软链接场景 (follow_symlinks=False 且源本身是链接)
    if src_is_link and not follow_symlinks:
        link_target = os.readlink(src_path)
        tmp_link = dest_parent / f".tmp_sym_{os.getpid()}_{uuid.uuid4().hex}"
        try:
            os.symlink(link_target, tmp_link)
            try:
                shutil.copystat(src_path, tmp_link, follow_symlinks=False)
            except (OSError, ValueError):
                pass

            try:
                os.replace(tmp_link, dest_path)
            except PermissionError:
                _force_unlock(tmp_link)
                _force_unlock(dest_path)
                os.replace(tmp_link, dest_path)
        finally:
            if tmp_link.is_symlink() or tmp_link.exists():
                try:
                    _force_unlock(tmp_link)
                    tmp_link.unlink()
                except OSError:
                    pass
        return dest_path

    # 6. 生成安全的临时文件名（必须与 dest 处于同一父目录下保障原子 replace）
    tmp_dest = dest_parent / f".tmp_cow_{os.getpid()}_{uuid.uuid4().hex}"

    cloned_ok = False
    try:
        # -------------------------------------------------------------------
        # 尝试 APFS clonefile 克隆
        # -------------------------------------------------------------------
        if _clonefile is not None:
            try:
                real_src = src_path.resolve() if follow_symlinks else src_path
                dest_parent_st = dest_parent.stat()
                real_src_st = real_src.stat()

                # clonefile 仅支持在同一 APFS 文件系统卷内部执行
                if real_src_st.st_dev == dest_parent_st.st_dev:
                    ret = _clonefile(os.fsencode(real_src), os.fsencode(tmp_dest), 0)
                    if ret == 0:
                        cloned_ok = True
                    else:
                        err = ctypes.get_errno()
                        if err == errno.ENOSPC:
                            raise OSError(errno.ENOSPC, "No space left on device")
            except OSError as e:
                if getattr(e, "errno", None) == errno.ENOSPC:
                    raise
            except Exception:
                pass

        # -------------------------------------------------------------------
        # 兜底：流式复制到临时文件
        # -------------------------------------------------------------------
        if not cloned_ok:
            shutil.copy2(src_path, tmp_dest, follow_symlinks=follow_symlinks)

        # -------------------------------------------------------------------
        # 原子覆盖目标文件
        # -------------------------------------------------------------------
        try:
            os.replace(tmp_dest, dest_path)
        except PermissionError:
            # 必须同时解锁源临时文件与目标文件，防止 UF_IMMUTABLE 导致 replace 失败
            _force_unlock(tmp_dest)
            _force_unlock(dest_path)
            os.replace(tmp_dest, dest_path)

    finally:
        # 确保临时文件抹除（清理前必须先解锁，避免残留不可删垃圾）
        if tmp_dest.is_symlink() or tmp_dest.exists():
            try:
                _force_unlock(tmp_dest)
                tmp_dest.unlink()
            except OSError:
                pass

    return dest_path