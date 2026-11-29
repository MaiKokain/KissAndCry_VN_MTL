import os
import json
import time
import glob
import urllib.request
import urllib.error
import re

# ================= CONFIGURATION =================
INPUT_DIR = "extracted"
OUTPUT_DIR = "tl"
API_KEY=""
API_URL="https://logfare.ai/v1/chat/completions"
MODEL = "logfare/auto"
BATCH_SIZE = 30
TARGET_CHAPTER = "chapter06-resources.assets-5621.json" # set to none to tl all file in extracted folder
REQUEST_DELAY=4.0
REQ_TIMEOUT=180
# =================================================


def contains_chinese(text):
    """Checks if a string still has Chinese characters (used for auto-resuming)."""
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def load_uabea_script(filepath, output_filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        orig_data = json.load(f)

    if os.path.exists(output_filepath):
        with open(output_filepath, "r", encoding="utf-8") as f:
            working_data = json.load(f)
    else:
        working_data = json.loads(json.dumps(orig_data))

    keys = orig_data["textMap"]["idToText"]["keys"]["Array"]
    orig_values = orig_data["textMap"]["idToText"]["values"]["Array"]
    working_values = working_data["textMap"]["idToText"]["values"]["Array"]
    key_to_index = {k: i for i, k in enumerate(keys)}

    ref_map = {item["rid"]: item for item in orig_data["references"]["RefIds"]}

    ordered_entries = []
    seen_indices = set()

    line_refs = orig_data.get("lines", {}).get("Array") or orig_data.get("playlist", {}).get("commands", {}).get("Array", [])

    for line_ref in line_refs:
        rid = line_ref["rid"]
        cmd = ref_map.get(rid)
        if not cmd or cmd.get("type", {}).get("class") != "PrintText":
            continue

        cmd_data = cmd.get("data", {})
        parts = cmd_data.get("Text", {}).get("value", {}).get("parts", {}).get("Array", [])
        author = cmd_data.get("AuthorId", {}).get("value", "") or "Narrator/Monologue"

        for part in parts:
            text_id = part.get("id", "")
            if text_id in key_to_index:
                idx = key_to_index[text_id]
                if idx not in seen_indices:
                    seen_indices.add(idx)
                    ordered_entries.append({
                        "index": idx,
                        "speaker": author,
                        "text": orig_values[idx],
                        # Trust any line already modified from the original file
                        "already_translated": working_values[idx] != orig_values[idx]
                    })

    for idx, text in enumerate(orig_values):
        if idx not in seen_indices:
            ordered_entries.append({
                "index": idx,
                "speaker": "Unknown",
                "text": text,
                "already_translated": working_values[idx] != orig_values[idx]
            })

    return working_data, ordered_entries

def extract_json_array(raw_text):
    # Remove markdown fences if present
    raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE)
    
    # Find the outermost [ ... ] array
    start = raw_text.find("[")
    end = raw_text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON array found in model response")
        
    json_str = raw_text[start : end + 1]
    # Remove accidental trailing commas before ] or }
    json_str = re.sub(r",\s*([\]}])", r"\1", json_str)
    return json.loads(json_str)


def translate_batch(batch, context_history):
    system_prompt = (
        "You are an expert visual novel localizer translating Simplified Chinese to natural English. "
        "The protagonist is Xu Kechun (许可纯), a depressed, cynical high school girl; Lin Xueru (林雪如) is her popular classmate. "
        "Rules:\n"
        "1. Translate every item in the input JSON array.\n"
        "2. Preserve exact 'index' numbers, '\\n' line breaks, and formatting.\n"
        "3. Return ONLY a valid JSON array of objects with 'index' and 'translation' keys. Do NOT output any text before or after the JSON array."
    )

    api_batch = [{"index": item["index"], "speaker": item["speaker"], "text": item["text"]} for item in batch]

    user_payload = {
        "previous_lines_for_context": context_history[-4:],
        "lines_to_translate": api_batch
    }

    req_body = json.dumps({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}
        ],
        "temperature": 0.0
    }).encode("utf-8")

    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }

    for attempt in range(5):
        try:
            req = urllib.request.Request(
                API_URL,
                data=req_body,
                headers=headers
            )
            with urllib.request.urlopen(req, timeout=REQ_TIMEOUT) as resp:
                result = json.loads(resp.read().decode("utf-8"))

            content = result["choices"][0]["message"]["content"]
            parsed = extract_json_array(content)
            translated_map = {item["index"]: item["translation"] for item in parsed}

            if all(item["index"] in translated_map for item in batch):
                return translated_map
            else:
                print(f"    [!] Missing IDs in response, retrying (attempt {attempt + 1}/5)...")

        except (urllib.error.HTTPError, json.JSONDecodeError, ValueError, KeyError, Exception) as e:
            print(f"    [!] Error ({e}), waiting 6s before retry (attempt {attempt + 1}/5)...")
            time.sleep(6)

    raise RuntimeError("Failed to translate batch after 5 attempts.")

# def translate_batch(batch, context_history):
#     system_prompt = (
#         "You are an expert visual novel localizer translating Simplified Chinese to natural English. "
#         "The protagonist is Xu Kechun (许可纯), a depressed, cynical high school girl; Lin Xueru (林雪如) is her popular classmate. "
#         "Rules:\n"
#         "1. Translate every item in the input JSON array.\n"
#         "2. Preserve exact 'index' numbers, '\\n' line breaks, and formatting.\n"
#         "3. Return ONLY a valid JSON array of objects with 'index' and 'translation' keys. No markdown fences or extra text."
#     )

#     api_batch = [{"index": item["index"], "speaker": item["speaker"], "text": item["text"]} for item in batch]

#     user_payload = {
#         "previous_lines_for_context": context_history[-4:],
#         "lines_to_translate": api_batch
#     }

#     req_body = json.dumps({
#         "model": MODEL,
#         "messages": [
#             {"role": "system", "content": system_prompt},
#             {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}
#         ],
#         "reasoning": {"enabled": True},
#         "temperature": 0.3
#     }).encode("utf-8")

#     headers = {
#         "Authorization": f"Bearer {OPENROUTER_API_KEY}",
#         "Content-Type": "application/json",
#         "X-Title": "Naninovel MTL"
#     }

#     for attempt in range(5):
#         try:
#             req = urllib.request.Request(
#                 "https://openrouter.ai/api/v1/chat/completions",
#                 data=req_body,
#                 headers=headers
#             )
#             with urllib.request.urlopen(req, timeout=60) as resp:
#                 result = json.loads(resp.read().decode("utf-8"))

#             content = result["choices"][0]["message"]["content"].strip()
#             if content.startswith("```"):
#                 content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip()

#             parsed = json.loads(content)
#             translated_map = {item["index"]: item["translation"] for item in parsed}

#             if all(item["index"] in translated_map for item in batch):
#                 return translated_map
#             else:
#                 print(f"    [!] Missing IDs in response, retrying (attempt {attempt + 1}/5)...")

#         except (urllib.error.HTTPError, json.JSONDecodeError, KeyError, Exception) as e:
#             print(f"    [!] Error ({e}), waiting 6s before retry (attempt {attempt + 1}/5)...")
#             time.sleep(6)

#     raise RuntimeError("Failed to translate batch after 5 attempts.")


def process_chapter(filepath):
    filename = os.path.basename(filepath)
    output_filepath = os.path.join(OUTPUT_DIR, filename)

    working_data, entries = load_uabea_script(filepath, output_filepath)
    values = working_data["textMap"]["idToText"]["values"]["Array"]

    pending_entries = [e for e in entries if not e["already_translated"]]
    done_count = len(entries) - len(pending_entries)

    print(f"\n=== Processing {filename} ({done_count}/{len(entries)} already done, {len(pending_entries)} remaining) ===")

    if not pending_entries:
        if not os.path.exists(output_filepath):
            with open(output_filepath, "w", encoding="utf-8") as f:
                json.dump(working_data, f, ensure_ascii=False, indent=2)
        return

    # Seed context with the last 4 already-translated lines before the first remaining line
    first_pending_pos = next(i for i, e in enumerate(entries) if not e["already_translated"])
    context_history = [
        {"speaker": e["speaker"], "en": values[e["index"]]}
        for e in entries[max(0, first_pending_pos - 4) : first_pending_pos]
    ]

    for i in range(0, len(pending_entries), BATCH_SIZE):
        batch = pending_entries[i : i + BATCH_SIZE]
        print(f"  Translating remaining lines {i + 1} to {min(i + BATCH_SIZE, len(pending_entries))}...")
        translated_map = translate_batch(batch, context_history)

        for item in batch:
            idx = item["index"]
            en_text = translated_map[idx]
            values[idx] = en_text
            context_history.append({"speaker": item["speaker"], "en": en_text})

        with open(output_filepath, "w", encoding="utf-8") as f:
            json.dump(working_data, f, ensure_ascii=False, indent=2)

        time.sleep(REQUEST_DELAY)

    print(f"=== Finished {filename} -> {output_filepath} ===")

def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    chapter_files = sorted(glob.glob(os.path.join(INPUT_DIR, "*.json")))

    if TARGET_CHAPTER:
        chapter_files = [f for f in chapter_files if os.path.basename(f) == TARGET_CHAPTER]

    if not chapter_files:
        print(f"Target file not found in '{INPUT_DIR}/'. Available files: {os.listdir(INPUT_DIR)}")
        return

    print(f"Processing: {[os.path.basename(f) for f in chapter_files]}")

    for filepath in chapter_files:
        process_chapter(filepath)

    print("\nFinished! Check the 'tl/' folder for your UABEA-ready JSON dump.")



if __name__ == "__main__":
    main()
