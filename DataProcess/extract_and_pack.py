import argparse
import concurrent.futures
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from merge_screenshot import combine_files


def parse_episode_num(filename: str):
    """从文件名中提取集数，支持 '第10话 ...' 或 '[P010]...'"""
    m = re.search(r"第(\d+)话", filename)
    if m:
        return int(m.group(1))
    m = re.search(r"\[P(\d+)\]", filename, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def extract_episode(task):
    ep_num, video_path, frames_root, width, height, quality, use_gpu, overwrite = task
    out_dir = Path(frames_root) / str(ep_num)
    out_dir.mkdir(parents=True, exist_ok=True)

    existing = list(out_dir.glob("frame_*.webp"))
    if existing and not overwrite:
        return ep_num, len(existing), 0.0, "skipped"

    if overwrite:
        for old in existing:
            old.unlink()

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    if use_gpu:
        cmd += ["-hwaccel", "cuda"]
    cmd += [
        "-i", str(video_path),
        "-vf", f"fps=1:round=up,scale={width}:{height}",
        "-start_number", "0",
        "-c:v", "libwebp",
        "-quality", str(quality),
        str(out_dir / "frame_%d.webp"),
    ]

    t0 = time.time()
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Episode {ep_num} ffmpeg failed: {res.stderr.strip()}")
    elapsed = time.time() - t0
    count = len(list(out_dir.glob("frame_*.webp")))
    return ep_num, count, elapsed, "ok"


def main():
    parser = argparse.ArgumentParser(description="按组批量抽帧、打包为 WebP + Index 并自动清理缓存")
    parser.add_argument("--video-dir", default="../frames/这就是中国", help="视频目录")
    parser.add_argument("--frames-root", default="../frames", help="临时抽帧根目录")
    parser.add_argument("--output-dir", default="../webp", help="最终产物输出目录")
    parser.add_argument("--width", type=int, default=320, help="单帧宽度")
    parser.add_argument("--height", type=int, default=180, help="单帧高度")
    parser.add_argument("--quality", type=int, default=75, help="WebP 质量 (0-100)")
    parser.add_argument("--workers", type=int, default=4, help="并发任务数")
    parser.add_argument("--no-gpu", action="store_true", help="禁用 CUDA 硬件解码")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已生成的分组产物与抽帧")
    parser.add_argument("--keep-cache", action="store_true", help="保留 frames/<集数>/ 临时抽帧缓存")
    args = parser.parse_args()

    video_dir = Path(args.video_dir)
    if not video_dir.exists():
        print(f"视频目录不存在: {video_dir}", file=sys.stderr)
        sys.exit(1)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    video_exts = {".mp4", ".mkv", ".avi", ".mov", ".flv"}
    groups = {}
    for p in sorted(video_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() not in video_exts:
            continue
        ep_num = parse_episode_num(p.name)
        if ep_num is None:
            print(f"跳过无法识别集数的文件: {p.name}")
            continue
        group_index = (ep_num - 1) // 10
        groups.setdefault(group_index, []).append((ep_num, p))

    if not groups:
        print("未找到可处理的视频文件。")
        sys.exit(1)

    t_all = time.time()
    for group_index in sorted(groups):
        ep_list = sorted(groups[group_index], key=lambda x: x[0])
        ep_nums = [ep for ep, _ in ep_list]
        output_file = output_dir / f"{group_index}.webp"
        index_file = output_dir / f"{group_index}.index"

        if output_file.exists() and index_file.exists() and not args.overwrite:
            print(f"[组 {group_index}] {output_file.name} / {index_file.name} 已存在，跳过 (集数: {ep_nums})")
            continue

        print(f"\n[组 {group_index}] 开始抽帧 (集数: {ep_nums}, workers={args.workers}, gpu={not args.no_gpu}, {args.width}x{args.height}, q={args.quality})...")
        tasks = [
            (
                ep_num, video_path, args.frames_root,
                args.width, args.height, args.quality,
                not args.no_gpu, args.overwrite,
            )
            for ep_num, video_path in ep_list
        ]

        t_group = time.time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = [executor.submit(extract_episode, t) for t in tasks]
            for fut in concurrent.futures.as_completed(futures):
                ep_num, count, elapsed, status = fut.result()
                if status == "skipped":
                    print(f"  P{ep_num:03d}: 已存在 {count} 帧，跳过")
                else:
                    print(f"  P{ep_num:03d}: 完成 {count} 帧 ({elapsed:.1f}s)")

        print(f"[组 {group_index}] 正在打包 -> {output_file} & {index_file} ...")
        combine_files(ep_nums, str(output_file), str(index_file))

        if not args.keep_cache:
            for ep_num in ep_nums:
                cache_dir = Path(args.frames_root) / str(ep_num)
                if cache_dir.is_dir():
                    shutil.rmtree(cache_dir)
            print(f"[组 {group_index}] 已清理临时抽帧缓存: {ep_nums}")

        print(f"[组 {group_index}] 完成，耗时: {time.time() - t_group:.1f}s")

    print(f"\n全部处理完成，总耗时: {time.time() - t_all:.1f}s")


if __name__ == "__main__":
    main()
