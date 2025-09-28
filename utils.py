import exiftool
import json
import logging
import os
import re
import struct

from pathlib import Path
from typing import Dict, Any, Optional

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