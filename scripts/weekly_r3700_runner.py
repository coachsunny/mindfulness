import asyncio
import datetime
import glob
import io
import json
import mimetypes
import os
import re
import subprocess
import sys
import urllib.request
import uuid

import edge_tts
import qrcode
from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFont

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSTS_DIR = os.path.join(ROOT_DIR, "_posts")
AUDIO_ROOT = os.path.join(ROOT_DIR, "assets", "audio")
SOCIAL_POSTS_DIR = os.path.join(ROOT_DIR, "social_posts")
SOCIAL_ASSETS_DIR = os.path.join(ROOT_DIR, "social_assets")
GUIDE_PATH = os.path.join(ROOT_DIR, "BEDTIME_MINDFULNESS_GUIDE.md")

VOICE = "zh-CN-YunjianNeural"
RATE = "-22%"
PITCH = "-6Hz"


def load_env():
    env_path = os.path.join(ROOT_DIR, ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def get_existing_weeks():
    posts = sorted(glob.glob(os.path.join(POSTS_DIR, "*.md")))
    weeks = []
    for p in posts:
        with open(p, "r", encoding="utf-8") as f:
            head = f.read(1500)
        m_week = re.search(r'^week:\s*["\']?(\d+)["\']?', head, re.MULTILINE)
        m_title = re.search(r'^title:\s*(.+)$', head, re.MULTILINE)
        if m_week:
            weeks.append((int(m_week.group(1)), m_title.group(1).strip() if m_title else "", os.path.basename(p)))
    weeks.sort(key=lambda x: x[0])
    return weeks


def generate_weekly_plan_json(client, next_week_num, today_str, existing_summary, guide_text):
    prompt = f"""你是「夜嶼靜心 · 睡前正念療癒誌」的主編與正念引導師。
今天是 {today_str}，現在要設計並撰寫 **Week {next_week_num:02d}** 的每週睡前正念冥想活動。

請先閱讀設計指南與 12 週多樣性藍圖（如果藍圖中已有對應週次的方向，請優先採用並深化；若已超過 12 週，請延續六大維度輪替設計全新主題）：
---
{guide_text}
---

目前已發布的週次（嚴禁重複相同的開場、呼吸法、感官切入點或學理）：
{existing_summary}

請以純 JSON 格式回傳以下所有欄位（不要使用 markdown ```json 圍欄，直接回傳合法 JSON）：
{{
  "slug": "簡短英文網址代稱（小寫連字號，例如 forest-rain-wooden-cabin）",
  "title": "繁體中文主標題——副標題",
  "tags": ["繁體標籤1", "繁體標籤2", "繁體標籤3", "助眠冥想"],
  "practice_duration": "12 分鐘",
  "posture": "繁體中文建議睡姿",
  "description": "繁體中文首頁卡片摘要（約 85~110 字）",
  "mindful_quote": "繁體中文最後一句睡前正念話語（第一人稱，無引號）",
  "guidance_script": [
    {{
      "time_pct": 0.00,
      "stage": "階段名稱（繁體）",
      "text": "符合「男性老者 · 磁性從容 · 智慧長者」口吻的溫柔引導詞（繁體中文）。句子簡練具象，以句號分隔。"
    }}
    // 請設計 7 到 9 個 time_pct 節點（從 0.00 到 0.94），最後一段 0.94 要唸出 mindful_quote 並道晚安。
  ],
  "body_markdown": "完整繁體中文四段式正文：\n## 一、 睡前正念小文章：...\n\n## 二、 背後的簡要學理：...\n（使用 <div class=\"theory-box\">...</div> 包覆）\n\n## 三、 10～15 分鐘睡前冥想：進行方式與引導語\n（使用 <div class=\"practice-step-box\"> 與 <div class=\"guidance-script-quote\"> 與 <span class=\"pause-hint\"> 包覆）\n\n## 四、 最後一句正念話語\n（以 > **「...」** 引用區塊呈現）",
  "wechat_post": "簡體中文純文字微信朋友圈貼文（嚴禁出現 #、**、> 等任何 Markdown 符號），結尾請附上直達網址：https://coachsunny.github.io/mindfulness/night/week{next_week_num:02d}-<你的slug>/",
  "poster_title_sc": "簡體中文海報主標題（10~15字以內，不含副標題）",
  "poster_subtitle_sc": "簡體中文海報副標題（18字以內）",
  "poster_quote_sc": "簡體中文海報底部正念金句（直接翻譯 mindful_quote，不含引號）",
  "poster_scene_prompt": "English prompt for a soothing 3:4 vertical night healing illustration in warm editorial painterly style, deep midnight indigo (#0E1525) and warm amber gold (#E8C07A) palette, depicting the exact sleeping scene for this week's theme. STRICTLY NO TEXT, NO LETTERS, NO NUMBERS anywhere in the image, leave dark calm space at top 28% and bottom 22% for typography."
}}
"""
    for model_name in ["gemini-3.8-flash", "gemini-2.5-flash", "gemini-2.5-pro"]:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.75,
                ),
            )
            return json.loads(resp.text)
        except Exception as e:
            print(f"[WARN] Text model {model_name} failed: {e}", file=sys.stderr)
    raise RuntimeError("All Gemini text models failed.")


def generate_poster_artwork(client, scene_prompt, out_ai_path):
    for model_name in ["gemini-3.1-flash-image", "gemini-2.5-flash-image"]:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=scene_prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["IMAGE"],
                    image_config=types.ImageConfig(aspect_ratio="3:4"),
                ),
            )
            for part in resp.candidates[0].content.parts:
                if part.inline_data and part.inline_data.data:
                    img = Image.open(io.BytesIO(part.inline_data.data)).convert("RGB")
                    img.save(out_ai_path, format="JPEG", quality=94)
                    return True
        except Exception as e:
            print(f"[WARN] Image model {model_name} failed: {e}", file=sys.stderr)
    return False


def pick_cjk_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def wrap_text(draw, text, font, max_width):
    lines = []
    current = ""
    for ch in text:
        test = current + ch
        bbox = draw.textbbox((0, 0), test, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = ch
    if current:
        lines.append(current)
    return lines


def compose_qr_poster(base_img_path, out_qr_path, week_num, title_sc, subtitle_sc, quote_sc, target_url):
    if os.path.exists(base_img_path):
        img = Image.open(base_img_path).convert("RGBA")
    else:
        img = Image.new("RGBA", (900, 1200), (14, 21, 37, 255))

    w, h = img.size
    # Subtle top and bottom dark vignette gradients for crisp readability
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    for y in range(int(h * 0.34)):
        alpha = int(195 * (1 - y / (h * 0.34)) ** 1.4)
        odraw.line([(0, y), (w, y)], fill=(11, 17, 32, alpha))
    for y in range(int(h * 0.72), h):
        ratio = (y - h * 0.72) / (h * 0.28)
        alpha = int(215 * (ratio ** 1.2))
        odraw.line([(0, y), (w, y)], fill=(11, 17, 32, alpha))

    img = Image.alpha_composite(img, overlay)
    draw = ImageDraw.Draw(img)

    eyebrow_font = pick_cjk_font(max(20, int(w * 0.025)), bold=False)
    title_font = pick_cjk_font(max(38, int(w * 0.056)), bold=True)
    sub_font = pick_cjk_font(max(24, int(w * 0.031)), bold=False)
    quote_font = pick_cjk_font(max(20, int(w * 0.026)), bold=False)
    qr_label_font = pick_cjk_font(max(13, int(w * 0.017)), bold=False)

    gold = (235, 196, 126, 255)
    ivory = (244, 238, 226, 240)
    soft_gold = (224, 198, 150, 230)

    # Top header
    eyebrow = f"夜屿静心 · WEEK {week_num:02d} 睡前正念冥想"
    eb_box = draw.textbbox((0, 0), eyebrow, font=eyebrow_font)
    draw.text(((w - (eb_box[2] - eb_box[0])) / 2, int(h * 0.055)), eyebrow, font=eyebrow_font, fill=soft_gold)

    t_lines = wrap_text(draw, title_sc, title_font, int(w * 0.86))
    cur_y = int(h * 0.105)
    for line in t_lines:
        lb = draw.textbbox((0, 0), line, font=title_font)
        draw.text(((w - (lb[2] - lb[0])) / 2, cur_y), line, font=title_font, fill=gold)
        cur_y += int((lb[3] - lb[1]) * 1.28)

    s_lines = wrap_text(draw, subtitle_sc, sub_font, int(w * 0.86))
    cur_y += int(h * 0.012)
    for line in s_lines:
        lb = draw.textbbox((0, 0), line, font=sub_font)
        draw.text(((w - (lb[2] - lb[0])) / 2, cur_y), line, font=sub_font, fill=ivory)
        cur_y += int((lb[3] - lb[1]) * 1.3)

    # Bottom-left quote
    quote_lines = wrap_text(draw, f"“{quote_sc}”", quote_font, int(w * 0.64))
    q_y = int(h * 0.92) - len(quote_lines) * int(w * 0.038)
    for line in quote_lines:
        draw.text((int(w * 0.06), q_y), line, font=quote_font, fill=ivory)
        q_y += int(w * 0.038)

    # Bottom-right QR code badge
    qr = qrcode.QRCode(border=1, box_size=8)
    qr.add_data(target_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#111829", back_color="#f7efe2").convert("RGBA")
    qr_size = int(w * 0.155)
    qr_img = qr_img.resize((qr_size, qr_size), Image.Resampling.LANCZOS)

    pad = int(w * 0.05)
    x = w - qr_size - pad
    y = h - qr_size - int(h * 0.065)

    badge_box = [x - 10, y - 10, x + qr_size + 10, y + qr_size + 32]
    draw.rectangle(badge_box, fill=(17, 24, 41, 225), outline=(235, 190, 118, 190), width=2)
    img.paste(qr_img, (x, y))

    lbl = "扫码进入睡前练习"
    lb = draw.textbbox((0, 0), lbl, font=qr_label_font)
    draw.text((x + (qr_size - (lb[2] - lb[0])) / 2, y + qr_size + 5), lbl, font=qr_label_font, fill=gold)

    img.convert("RGB").save(out_qr_path, format="JPEG", quality=95)


async def generate_audio_cues(week_num, cues):
    week_str = f"week{week_num:02d}"
    out_dir = os.path.join(AUDIO_ROOT, week_str)
    os.makedirs(out_dir, exist_ok=True)
    for idx, cue in enumerate(cues):
        out_path = os.path.join(out_dir, f"cue-{idx}.mp3")
        raw_text = cue["text"]
        clean_text = re.sub(r"[「」“”『』\"]", "", raw_text)
        clean_text = re.sub(r"([。；！…？?]+)", r"\1 ， ", clean_text)
        communicate = edge_tts.Communicate(clean_text, VOICE, rate=RATE, pitch=PITCH)
        await communicate.save(out_path)
        print(f"  [Audio] Saved {out_path}")


def send_telegram_text(token, chat_id, text):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text, "disable_web_page_preview": False}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_telegram_photo(token, chat_id, photo_path, caption=""):
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    boundary = uuid.uuid4().hex
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n".encode("utf-8")
    ]
    if caption:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n{caption[:1024]}\r\n".encode("utf-8"))
    fname = os.path.basename(photo_path)
    mime = mimetypes.guess_type(photo_path)[0] or "image/jpeg"
    with open(photo_path, "rb") as f:
        data = f.read()
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{fname}\"\r\nContent-Type: {mime}\r\n\r\n".encode("utf-8")
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    req = urllib.request.Request(url, data=b"".join(parts), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def write_post_markdown(post_path, week_num, today_str, data):
    tags_str = ", ".join(data["tags"])
    lines = [
        "---",
        "layout: post",
        f'week: "{week_num:02d}"',
        f'title: {data["title"]}',
        f"date: {today_str}",
        f"tags: [{tags_str}]",
        f'practice_duration: {data["practice_duration"]}',
        f'posture: {data["posture"]}',
        "read_time: 5",
        f'description: {data["description"]}',
        f'mindful_quote: {data["mindful_quote"]}',
        "guidance_script:",
    ]
    for cue in data["guidance_script"]:
        stage_escaped = cue["stage"].replace('"', '\\"')
        text_escaped = cue["text"].replace('"', '\\"')
        lines.append(f'  - time_pct: {cue["time_pct"]:.2f}')
        lines.append(f'    stage: "{stage_escaped}"')
        lines.append(f'    text: "{text_escaped}"')
    lines.append("---")
    lines.append("")
    lines.append(data["body_markdown"].strip())
    lines.append("")
    with open(post_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    load_env()
    os.makedirs(SOCIAL_POSTS_DIR, exist_ok=True)
    os.makedirs(SOCIAL_ASSETS_DIR, exist_ok=True)

    today_str = datetime.datetime.now().strftime("%Y-%m-%d")
    existing = get_existing_weeks()
    next_week_num = (existing[-1][0] + 1) if existing else 1
    existing_summary = "\n".join([f"- Week {w:02d}: {t} ({fn})" for w, t, fn in existing])

    with open(GUIDE_PATH, "r", encoding="utf-8") as f:
        guide_text = f.read()

    client = genai.Client()
    print(f"[INFO] Designing Week {next_week_num:02d} via Gemini...")
    data = generate_weekly_plan_json(client, next_week_num, today_str, existing_summary, guide_text)

    slug = re.sub(r"[^a-z0-9-]", "-", data["slug"].lower()).strip("-")
    post_filename = f"{today_str}-week{next_week_num:02d}-{slug}.md"
    post_path = os.path.join(POSTS_DIR, post_filename)
    target_url = f"https://coachsunny.github.io/mindfulness/night/week{next_week_num:02d}-{slug}/"

    # Ensure wechat_post ends with exact URL
    wechat_text = data["wechat_post"].strip()
    if target_url not in wechat_text:
        wechat_text += f"\n\n👇 点击链接（或长按识别下图二维码）直接进入今晚的睡前练习：\n{target_url}"

    write_post_markdown(post_path, next_week_num, today_str, data)
    print(f"[OK] Wrote post: {post_path}")

    wechat_path = os.path.join(SOCIAL_POSTS_DIR, f"{today_str}-week{next_week_num:02d}-wechat-post.md")
    with open(wechat_path, "w", encoding="utf-8") as f:
        f.write(wechat_text + "\n")

    print("[INFO] Generating Mandarin elder voice MP3 cues...")
    asyncio.run(generate_audio_cues(next_week_num, data["guidance_script"]))

    ai_img_path = os.path.join(SOCIAL_ASSETS_DIR, f"{today_str}-week{next_week_num:02d}-{slug}-ai.jpg")
    qr_img_path = os.path.join(SOCIAL_ASSETS_DIR, f"{today_str}-week{next_week_num:02d}-{slug}-qr.jpg")
    print("[INFO] Generating poster artwork...")
    generate_poster_artwork(client, data["poster_scene_prompt"], ai_img_path)
    compose_qr_poster(
        ai_img_path,
        qr_img_path,
        next_week_num,
        data["poster_title_sc"],
        data["poster_subtitle_sc"],
        data["poster_quote_sc"],
        target_url,
    )
    print(f"[OK] Created QR poster: {qr_img_path}")

    # Git commit & push
    push_ok = False
    push_msg = ""
    try:
        subprocess.run(["git", "-C", ROOT_DIR, "add", f"_posts/{post_filename}", f"assets/audio/week{next_week_num:02d}"], check=True)
        subprocess.run(["git", "-C", ROOT_DIR, "commit", "-m", f"發布 Week {next_week_num:02d}：{data['title']}（r3700 自動排程）"], check=True)
        subprocess.run(["git", "-C", ROOT_DIR, "push", "origin", "main"], check=True)
        push_ok = True
        push_msg = "✅ 已自動推送至 GitHub Pages（約 1 分鐘後生效）"
    except Exception as e:
        push_msg = f"⚠️ Git 推送失敗（請確認 GitHub Deploy Key 寫入權限）：{e}"

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if token and chat_id:
        summary = (
            f"📌 【夜嶼靜心 · r3700 每週自動排程完成】\n\n"
            f"🌙 本週主題：Week {next_week_num:02d}《{data['title']}》\n"
            f"{push_msg}\n"
            f"🔗 練習直達網址：\n{target_url}"
        )
        send_telegram_text(token, chat_id, summary)
        send_telegram_text(token, chat_id, wechat_text)
        send_telegram_photo(token, chat_id, qr_img_path, caption=f"🌙 Week {next_week_num:02d} 睡前正念海報圖卡（含掃碼直達二維碼）")
        print("[OK] Telegram notifications sent.")


if __name__ == "__main__":
    main()
