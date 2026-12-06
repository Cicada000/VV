import os
from PIL import Image
# 添加 ANTIALIAS 兼容性处理
Image.ANTIALIAS = Image.Resampling.LANCZOS

import numpy as np
import json
import re
from collections import defaultdict
from paddleocr import TextRecognition
import traceback
import logging
from params import (
    USE_GPU_OCR,
    OCR_MODEL_NAME,
    OCR_MODEL_DIR
)

class SubtitleExtractor:
    def __init__(self):
        logging.disable(logging.WARNING)
        kwargs = {
            "model_name": OCR_MODEL_NAME,
            "device": "gpu:0" if USE_GPU_OCR else "cpu",
        }
        if OCR_MODEL_DIR and os.path.exists(OCR_MODEL_DIR):
            kwargs["model_dir"] = OCR_MODEL_DIR
        self.ocr = TextRecognition(**kwargs)

        self.subtitle_area = (235, 900, 235 + 1200, 900 + 90)
        self.pattern = r'([^_]+)_(\d+m\d+s)_sim_(\d+\.\d+)'
        self.subtitles_dict = defaultdict(list)

    def clean_text(self, text):
        """使用正则清理文本末尾的标点符号和多余空格"""
        if not text:
            return text
        # 清理末尾的标点符号和空格
        # 匹配末尾的：中文标点、英文标点、空格
        return re.sub(r'[\u3000-\u303F\uFF00-\uFFEF\u2000-\u206F.,!?;:\s]+$', '', text.strip())

    def parse_timestamp(self, timestamp):
        """将时间戳 (如 "2m28s") 转换为总秒数"""
        match = re.match(r'(\d+)m(\d+)s', timestamp)
        if match:
            minutes, seconds = map(int, match.groups())
            return minutes * 60 + seconds
        return 0

    def process_image(self, img_path):
        try:
            img = Image.open(img_path).convert("RGB")

            if img.size != (1920, 1080):
                w, h = img.size
                sx, sy = w / 1920.0, h / 1080.0
                crop_box = (
                    int(round(self.subtitle_area[0] * sx)),
                    int(round(self.subtitle_area[1] * sy)),
                    int(round(self.subtitle_area[2] * sx)),
                    int(round(self.subtitle_area[3] * sy)),
                )
            else:
                crop_box = self.subtitle_area

            # 裁剪字幕区域 (PaddleOCR 3.x 接受 BGR numpy 数组)
            subtitle_img = img.crop(crop_box)
            img_array = np.array(subtitle_img)[:, :, ::-1].copy()

            # 只进行单行文字识别 (PP-OCRv5)
            results = self.ocr.predict(input=img_array)

            # 释放内存
            img.close()
            subtitle_img.close()
            del img, subtitle_img, img_array

            if results:
                first = results[0]
                text = first["rec_text"] if isinstance(first, dict) else getattr(first, "rec_text", "")
                text = self.clean_text(str(text).strip())
                return text or None
            return None
            
        except Exception as e:
            print(f"Error processing image {img_path}:")
            traceback.print_exc()
            return None

    def process_frames(self, input_folder, output_folder):
        """处理文件夹中的所有帧并生成字幕"""
        if not os.path.exists(output_folder):
            os.makedirs(output_folder)

        for filename in sorted(os.listdir(input_folder)):
            if not filename.endswith(('.jpg', '.png')):
                continue
            
            match = re.match(self.pattern, filename)
            if not match:
                 continue
            
            title, timestamp, similarity = match.groups()
            video_title = f"{title}"
            print(f"处理文件: {filename}")
            
            img_path = os.path.join(input_folder, filename)
            text = self.process_image(img_path)
            
            if not text:
                continue

            print(f"识别到文本: {text}")
            
            self.subtitles_dict[video_title].append({
                "timestamp": timestamp,
                "similarity": float(similarity),
                "text": text
            })

        # 保存字幕文件
        for video_title, subtitles in self.subtitles_dict.items():
            sorted_subtitles = sorted(subtitles, key=lambda x: self.parse_timestamp(x["timestamp"]))
            deduped = []
            group = []
            for entry in sorted_subtitles:
                if not group:
                    group.append(entry)
                else:
                    prev_time = self.parse_timestamp(group[-1]["timestamp"])
                    curr_time = self.parse_timestamp(entry["timestamp"])
                    if entry["text"] == group[0]["text"] and curr_time - prev_time == 1:
                        group.append(entry)
                    else:
                        if len(group) > 1:
                            deduped.append(max(group, key=lambda x: x["similarity"]))
                        else:
                            deduped.extend(group)
                        group = [entry]
            if group:
                if len(group) > 1:
                    deduped.append(max(group, key=lambda x: x["similarity"]))
                else:
                    deduped.extend(group)

            output_json = os.path.join(output_folder, f"{video_title}.json")
            try:
                with open(output_json, 'w', encoding='utf-8') as f:
                    json.dump(deduped, f, ensure_ascii=False, indent=4)
                print(f"成功保存 {video_title} 的字幕")
            except Exception as e:
                print(f"保存文件时出错: {str(e)}")

        print("\n处理完成")