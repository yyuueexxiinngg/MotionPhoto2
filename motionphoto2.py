#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import codecs
import exiftool
import filecmp
import itertools
import logging
import os
import shutil
import sys
import datetime

from pathlib import Path
from gooey import GooeyParser

from Muxer import Muxer
from utils import is_motion_photo, extract_video_from_image, input_output_binary_compare, load_defaults, save_defaults, \
    find_existing_file_in_subdirs, copy_or_clone

logging.basicConfig(
    handlers=[logging.StreamHandler(sys.stdout)],
    level=logging.DEBUG,
    format="[%(asctime)s] [%(levelname)s] [%(name)s] - %(message)s",
    datefmt="%d/%m/%Y %H:%M:%S"
)


class Unbuffered(object):
    def __init__(self, stream):
        self.stream = stream

    def write(self, data):
        self.stream.write(data)
        self.stream.flush()

    def writelines(self, datas):
        self.stream.writelines(datas)
        self.stream.flush()

    def __getattr__(self, attr):
        return getattr(self.stream, attr)


def main():
    defaults = load_defaults()

    parser = GooeyParser(
        prog="MotionPhoto2",
        description="Mux HEIC and JPG Live Photos into Google/Samsung Motion Photos",
    )

    dir_group = parser.add_argument_group(
        "Process a Directory",
        gooey_options={'columns': 4}
    )

    dir_group.add_argument(
        "-id",
        "--input-directory",
        metavar="Input Directory",
        help="Mux all the photos and videos in a directory",
        widget='DirChooser',
        gooey_options={'full_width': True, 'initial_value': defaults['input_directory']}
    )

    dir_group.add_argument(
        "-r",
        "--recursive",
        metavar="Recursive",
        action="store_true",
        help="Recursively process subdirectories",
        gooey_options={'initial_value': defaults['recursive']}
    )

    dir_group.add_argument(
        "-em",
        "--exif-match",
        metavar="Match by EXIF",
        action="store_true",
        help="Match files by Live Photo metadata",
        gooey_options={'initial_value': defaults['exif_match']}
    )

    dir_group.add_argument(
        "-im",
        "--incremental-mode",
        metavar="Incremental Mode",
        action="store_true",
        help="Skip photos already muxed in output",
        gooey_options={'initial_value': defaults['incremental_mode']}
    )

    dir_group.add_argument(
        "-cu",
        "--copy-unmuxed",
        metavar="Copy Unmuxed",
        action="store_true",
        help="Copy other files",
        gooey_options={'initial_value': defaults['copy_unmuxed']}
    )

    dir_group.add_argument(
        "-od",
        "--output-directory",
        metavar="Output Directory",
        help="Directory where to save the resulting Motion Photos",
        widget='DirChooser',
        gooey_options={'full_width': True, 'initial_value': defaults['output_directory']}
    )

    settings_group = parser.add_argument_group(
        "Settings",
        gooey_options={'columns': 4}
    )

    settings_group.add_argument(
        "-dv",
        "--delete-video",
        metavar="Delete Video",
        action="store_true",
        help="Delete video after muxing",
        gooey_options={'initial_value': defaults['delete_video']}
    )

    settings_group.add_argument(
        "-o",
        "--overwrite",
        metavar="Overwrite",
        action="store_true",
        help="Overwrite the original image",
        gooey_options={'initial_value': defaults['overwrite']}
    )

    settings_group.add_argument(
        "-kt",
        "--keep-temp",
        metavar="Keep Temp",
        action="store_true",
        help="Keep muxing temp files",
        gooey_options={'initial_value': defaults['keep_temp']}
    )

    settings_group.add_argument(
        "-v",
        "--verbose",
        metavar="Verbose",
        action="store_true",
        help="Verbose output",
        gooey_options={'initial_value': defaults['verbose']}
    )

    file_group = parser.add_argument_group(
        "Process a Single File"
    )

    file_group.add_argument(
        "-ii",
        "--input-image",
        metavar="Input Image",
        help="Input file image (.heic, .jpg)",
        widget='FileChooser',
        gooey_options={
            'wildcard':
                "HEIC file|*.heic|"
                "HEIF file|*.heif|"
                "JPG file|*.jpg|"
                "All files (*.*)|*.*",
            'message': "Select image file",
            'initial_value': defaults['input_image']
        }
    )

    file_group.add_argument(
        "-iv",
        "--input-video",
        metavar="Input Video",
        help="Input file video (.mov, .mp4)",
        widget='FileChooser',
        gooey_options={
            'wildcard':
                "MOV file|*.mov|"
                "MP4 file|*.mp4|"
                "All files (*.*)|*.*",
            'message': "Select video file",
            'initial_value': defaults['input_video']
        }
    )

    file_group.add_argument(
        "-of",
        "--output-file",
        metavar="Output File",
        help="Output Live Photo filename",
        widget='FileSaver',
        gooey_options={
            'wildcard':
                "HEIC file|*.heic|"
                "HEIF file|*.heif|"
                "JPG file|*.jpg|"
                "All files (*.*)|*.*",
            'message': "Target image file",
            'initial_value': defaults['output_file']
        }
    )

    file_group.add_argument(
        "-nx",
        "--no-xmp",
        metavar="No XMP",
        action="store_true",
        help="No XMP processing (just glue image and video using Samsung tags)",
        gooey_options={'visible': False, 'initial_value': defaults['no_xmp']}
    )

    args = parser.parse_args()

    if sys.stdout.encoding != 'UTF-8':
        sys.stdout = Unbuffered(codecs.getwriter('utf-8')(sys.stdout.buffer, 'strict'))
    if sys.stderr.encoding != 'UTF-8':
        sys.stderr = Unbuffered(codecs.getwriter('utf-8')(sys.stderr.buffer, 'strict'))

    if args.input_directory is not None and (
            args.input_image is not None or args.input_video is not None
    ):
        print("[ERROR] Input directory cannot be use with input-image or input-video")
        sys.exit(1)
    if args.input_directory is None:
        if args.input_image is None or args.input_video is None:
            print("[ERROR] Please provide both input image/video or input directory")
            sys.exit(1)
    if args.output_directory is None and args.copy_unmuxed is True:
        print("[ERROR] Copy unmuxed cannot be used without output directory")
        sys.exit(1)
    if args.output_directory is None and args.incremental_mode is True:
        print("[ERROR] Incremental mode cannot be used without output directory")
        sys.exit(1)
    if args.output_directory is not None and args.overwrite is True:
        print("[ERROR] Output directory cannot be use overwrite option")
        sys.exit(1)
    if args.output_file is not None and args.overwrite is True:
        print("[ERROR] Output file cannot be use overwrite option")
        sys.exit(1)
    if args.copy_unmuxed is True and args.overwrite is True:
        print("[ERROR] Copy Unmuxed cannot be used with overwrite option")
        sys.exit(1)
    if args.copy_unmuxed is True and args.delete_video is True:
        print("[ERROR] Copy Unmuxed cannot be used with delete-video option")
        sys.exit(1)
    if args.output_directory is not None:
        output_directory = f"{Path(args.output_directory).resolve()}"
        if os.path.exists(output_directory) is False:
            os.mkdir(output_directory)
        elif os.path.isfile(output_directory):
            print("[ERROR] Output directory cannot be a file")
            sys.exit(1)
        elif args.copy_unmuxed is not None:
            input_directory = f"{Path(args.input_directory).resolve()}"
            if os.path.samefile(input_directory,
                                output_directory):
                print("[ERROR] Output directory cannot be the same as input directory")

    defaults['input_directory'] = args.input_directory
    defaults['recursive'] = args.recursive
    defaults['exif_match'] = args.exif_match
    defaults['incremental_mode'] = args.incremental_mode
    defaults['copy_unmuxed'] = args.copy_unmuxed
    defaults['output_directory'] = args.output_directory
    defaults['delete_video'] = args.delete_video
    defaults['overwrite'] = args.overwrite
    defaults['keep_temp'] = args.keep_temp
    defaults['verbose'] = args.verbose
    defaults['input_image'] = args.input_image
    defaults['input_video'] = args.input_video
    defaults['output_file'] = args.output_file
    defaults['no_xmp'] = args.no_xmp
    save_defaults(defaults)

    logger = logging.getLogger("ExifTool")
    logger.setLevel(logging.DEBUG if args.verbose else logging.INFO)

    with exiftool.ExifToolHelper(
            encoding="utf-8",
            logger=logger if args.verbose is True else None
    ) as et:

        if args.input_directory is not None:
            print(f"Converting files in {args.input_directory}")
            input_directory = Path(args.input_directory).resolve()
            main_output_directory = Path(args.output_directory).resolve() if args.output_directory else None
            run_output_directory = None

            all_relative_files = []
            if args.recursive:
                for root, _, filenames in os.walk(input_directory):
                    for filename in filenames:
                        rel_path = (Path(root) / filename).relative_to(input_directory)
                        all_relative_files.append(str(rel_path))
            else:
                for filename in os.listdir(input_directory):
                    if os.path.isfile(input_directory / filename):
                        all_relative_files.append(filename)

            images_in_dir = [f for f in all_relative_files if Path(f).suffix.lower() in [".heic", ".heif", ".avif", ".jpg", ".jpeg"]]
            image_paths_full = [input_directory / img for img in images_in_dir]

            image_metadatas_raw = []
            for img_full_path in image_paths_full:
                try:
                    meta = et.get_metadata([str(img_full_path)])[0]
                    image_metadatas_raw.append(meta)
                except Exception as e:
                    logging.getLogger(__name__).warning(f"Failed to get metadata for {img_full_path}: {e}")
                    image_metadatas_raw.append({})

            image_metadatas_map = {
                str(Path(img_full_path).relative_to(input_directory)): meta
                for img_full_path, meta in zip(image_paths_full, image_metadatas_raw)
            }

            remaining_files = set(all_relative_files)

            stats = {
                "muxed": 0,
                "copied": 0,
                "skipped_muxed": 0,
                "skipped_unmuxed": 0,
                "new_files": []
            }

            def get_run_output_directory():
                nonlocal run_output_directory
                if args.incremental_mode and main_output_directory and run_output_directory is None:
                    timestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                    run_output_directory = main_output_directory / timestamp
                    print(f"Incremental run: New files for this session will be saved in: {run_output_directory}")
                return run_output_directory

            if not args.exif_match:
                print("Running in filename matching mode.")
                i = 0
                for image in images_in_dir:
                    if image not in remaining_files: continue
                    i += 1
                    image_path = Path(image)
                    current_image_meta = image_metadatas_map.get(str(image_path), {})

                    # Check if source image is already a motion photo
                    if is_motion_photo(input_directory / image, et):
                        remaining_files.discard(image)
                        print(f"Input {image} is already a motion photo, skipping muxing...")
                        continue

                    match_found = False
                    potential_videos = [f for f in all_relative_files if Path(f).stem == image_path.stem and Path(f).suffix.lower() in [".mp4", ".mov"]]
                    for video in potential_videos:
                        if video not in remaining_files: continue

                        match_found = True

                        print(f"=========================[{i}/{len(images_in_dir)}]")

                        if args.incremental_mode and main_output_directory:
                            expected_output_ext = current_image_meta.get('File:FileTypeExtension')

                            existing_output_file = find_existing_file_in_subdirs(
                                main_output_directory,
                                image_path,
                                expected_output_ext
                            )

                            if existing_output_file and input_output_binary_compare(str(input_directory / video), str(existing_output_file)):
                                print(f"Destination {image} found in a previous run ({existing_output_file}), skipping...")
                                stats["skipped_muxed"] += 1
                                remaining_files.discard(image)
                                remaining_files.discard(video)
                                break

                        current_run_dir = get_run_output_directory()
                        if current_run_dir and not current_run_dir.exists():
                            current_run_dir.mkdir(parents=True, exist_ok=True)

                        output_subdirectory = current_run_dir / image_path.parent if current_run_dir else None
                        if output_subdirectory and not output_subdirectory.exists():
                            output_subdirectory.mkdir(parents=True, exist_ok=True)

                        Muxer(
                            image_fpath=str(input_directory / image),
                            video_fpath=str(input_directory / video),
                            exiftool=et,
                            output_directory=str(output_subdirectory) if output_subdirectory else None,
                            delete_video=args.delete_video,
                            delete_temp=not args.keep_temp,
                            overwrite=args.overwrite,
                            no_xmp=args.no_xmp,
                            verbose=args.verbose,
                        ).mux()

                        stats["muxed"] += 1
                        stats["new_files"].append(f"[Muxed] {str(image_path)}")

                        remaining_files.discard(image)
                        remaining_files.discard(video)
                        break
                    if not match_found:
                        print(f"No matching video found for {image}")
            else: # match by exif
                print("Running in EXIF matching mode.")

                content_id_to_video = {}
                current_videos_for_exif_match = [f for f in all_relative_files if f in remaining_files and Path(f).suffix.lower() in [".mp4", ".mov"]]

                batch_size = 50
                for k in range(0, len(current_videos_for_exif_match), batch_size):
                    batch_videos = current_videos_for_exif_match[k:k+batch_size]
                    batch_video_paths_full = [input_directory / vid for vid in batch_videos]
                    batch_video_metadatas = et.get_metadata([str(p) for p in batch_video_paths_full])
                    for meta, vid_rel_path in zip(batch_video_metadatas, batch_videos):
                        content_id = meta.get('QuickTime:ContentIdentifier')
                        if content_id:
                            content_id_to_video.setdefault(content_id.strip(), []).append(vid_rel_path)

                i = 0
                for img in images_in_dir:
                    if img not in remaining_files: continue
                    i += 1
                    image_path = Path(img)
                    current_image_meta = image_metadatas_map.get(str(image_path), {})

                    if is_motion_photo(input_directory / img, et):
                        remaining_files.discard(img)
                        print(f"Input {img} is already a motion photo, skipping muxing...")
                        continue

                    content_id = current_image_meta.get('MakerNotes:ContentIdentifier')
                    if content_id and content_id.strip() in content_id_to_video:
                        matched_videos = content_id_to_video[content_id.strip()]

                        video_to_mux = None
                        for v in matched_videos:
                            if v in remaining_files:
                                video_to_mux = v
                                break

                        if video_to_mux is None:
                            print(f"No available matching video found in remaining files for {img}, skipping.")
                            continue

                        print(f"=========================[{i}/{len(images_in_dir)}]")

                        if args.incremental_mode and main_output_directory:
                            expected_output_ext = current_image_meta.get('File:FileTypeExtension')

                            existing_output_file = find_existing_file_in_subdirs(
                                main_output_directory,
                                image_path,
                                expected_output_ext
                            )
                            if existing_output_file and input_output_binary_compare(str(input_directory / video_to_mux), str(existing_output_file)):
                                print(f"Destination {img} found in a previous run ({existing_output_file}), skipping...")
                                stats["skipped_muxed"] += 1
                                remaining_files.discard(img)
                                for v in matched_videos:
                                    remaining_files.discard(v)
                                continue

                        current_run_dir = get_run_output_directory()
                        if current_run_dir and not current_run_dir.exists():
                            current_run_dir.mkdir(parents=True, exist_ok=True)

                        output_subdirectory = current_run_dir / image_path.parent if current_run_dir else None
                        if output_subdirectory and not output_subdirectory.exists():
                            output_subdirectory.mkdir(parents=True, exist_ok=True)

                        Muxer(
                            image_fpath=str(input_directory / img),
                            video_fpath=str(input_directory / video_to_mux),
                            exiftool=et,
                            output_directory=str(output_subdirectory) if output_subdirectory else None,
                            delete_video=args.delete_video,
                            delete_temp=not args.keep_temp,
                            overwrite=args.overwrite,
                            no_xmp=args.no_xmp,
                            verbose=args.verbose,
                        ).mux()

                        stats["muxed"] += 1
                        stats["new_files"].append(f"[Muxed] {str(image_path)}")

                        remaining_files.discard(img)
                        for v in matched_videos:
                            remaining_files.discard(v)
                    else:
                        print(f"No matching video found for {img}")

            if args.copy_unmuxed:
                print("=" * 25)
                files_to_copy = sorted(list(remaining_files))
                if files_to_copy:
                    print(f"Copying {len(files_to_copy)} unmuxed files...")
                else:
                    print("No new unmuxed files to copy.")

                for file in files_to_copy:
                    file_path = Path(file)

                    if args.incremental_mode and main_output_directory:
                        existing_output_file = find_existing_file_in_subdirs(
                            main_output_directory,
                            file_path
                        )

                        if existing_output_file and filecmp.cmp(input_directory / file, existing_output_file, shallow=False):
                            if args.verbose:
                                print(f"[DEBUG] File {file} already exists in a previous run and is identical, skipping copy...")
                            stats["skipped_unmuxed"] += 1
                            continue

                    current_run_dir = get_run_output_directory()
                    if current_run_dir and not current_run_dir.exists():
                        current_run_dir.mkdir(parents=True, exist_ok=True)

                    output_subdirectory = current_run_dir / file_path.parent if current_run_dir else None

                    if output_subdirectory:
                        if not output_subdirectory.exists():
                            output_subdirectory.mkdir(parents=True, exist_ok=True)
                        print(f"Copying {file} to {output_subdirectory}")
                        copy_or_clone(input_directory / file, output_subdirectory)
                        stats["copied"] += 1
                        stats["new_files"].append(f"[Copied] {str(file_path)}")

            print("=" * 25)

            total_skipped = stats["skipped_muxed"] + stats["skipped_unmuxed"]
            total_new = stats["muxed"] + stats["copied"]

            print("Run Summary:")
            print(f"  - New Motion Photos created: {stats['muxed']}")
            print(f"  - New unmuxed files copied: {stats['copied']}")
            print(f"  - Total new files processed: {total_new}")
            print(f"  - Skipped (already exist): {total_skipped}")

            if total_new > 0 and args.verbose:
                print("\nList of new files processed in this run:")
                for new_file in stats["new_files"]:
                    print(f"  - {new_file}")

            print("Done.")
        else:
            Muxer(
                image_fpath=args.input_image,
                video_fpath=args.input_video,
                exiftool=et,
                output_fpath=args.output_file,
                output_directory=args.output_directory,
                delete_video=args.delete_video,
                delete_temp=not args.keep_temp,
                overwrite=args.overwrite,
                no_xmp=args.no_xmp,
                verbose=args.verbose,
            ).mux()

if __name__ == "__main__":
    if len(sys.argv) == 1:
        from gooey import Gooey
        main = Gooey(program_name='MotionPhoto2',
                     default_size=(1100, 820),
                     progress_regex=r"^=+\[(\d+)/(\d+)]$",
                     progress_expr="x[0] / x[1] * 100",
                     show_restart_button=False,
                     )(main)
    if '--ignore-gooey' in sys.argv:
        sys.argv.remove('--ignore-gooey')
    main()