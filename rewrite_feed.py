import os, re, json, time, html as H
import urllib.parse
from urllib.parse import urlparse, urljoin, parse_qs
import feedparser, requests, trafilatura
from bs4 import BeautifulSoup
import openai

BASE = os.path.dirname(os.path.abspath(__file__))
FEEDS_FILE = os.path.join(BASE, "feeds.txt")
SEEN_FILE = os.path.join(BASE, "seen.json")

MAX_PER_RUN = int(os.getenv("MAX_PER_RUN", "3"))
MIN_SOURCE_CHARS = 100
CATEGORY_ID = int(os.getenv("CATEGORY_ID", "0") or 0) # Haryana News Category ID
UA = "Mozilla/5.0 (compatible; HaryanaNewsBot/1.0)"

# --- WORDPRESS SETUP (ncradarsh.com) ---
WP_URL = "https://ncradarsh.com/wp-json/wp/v2/posts"
WP_MEDIA = "https://ncradarsh.com/wp-json/wp/v2/media"
WP_AUTH = (os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])

# --- GEMINI SETUP ---
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

if not GEMINI_KEY:
    raise Exception("GEMINI_API_KEY missing!")

gemini_client = openai.OpenAI(
    api_key=GEMINI_KEY,
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
)

PROMPT = """You are a local news editor for Haryana (Gurugram & Faridabad). 
Read the source article and write a fresh, original news report in simple Hindi/English mix.
Return ONLY a JSON object with these keys:
{
 "summary": "3-4 lines summarizing the news in simple Hindi (what happened, where, when)",
 "meta_description": "150-160 character summary for Google search snippet",
 "meta_keywords": ["keyword1", "keyword2", "keyword3", "keyword4"],
 "body_sections": [
   {"heading": "Main Update", "content": ["point1", "point2"]},
   {"heading": "What Officials Said", "content": ["quote or official statement"]},
   {"heading": "Impact / What Next", "content": ["impact on public", "next steps"]}
 ],
 "source_name": "Name of the original news source (e.g., Times of India, Hindustan)",
 "source_url": "Original URL if available",
 "location": "Gurugram | Faridabad | Haryana | NCR"
}
Rules:
- DO NOT COPY the original article. Rewrite completely in your own words.
- Always attribute the source by name ("Source: ...").
- Never invent facts, quotes, or numbers.
- Keep it factual and neutral.
- If the source is not about Gurugram/Faridabad/Haryana, return empty summary.

Source Text:
"""

# ---------------- helpers ----------------
def read_lines(path):
    if not os.path.exists(path): return []
    with open(path, encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]

def load_seen():
    if os.path.exists(SEEN_FILE):
        try:
            with open(SEEN_FILE, encoding="utf-8") as f: return set(json.load(f))
        except: return set()
    return set()

def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, ensure_ascii=False, indent=0)

def is_local_news(title):
    t = title.lower()
    keywords = [
        "gurugram", "gurgaon", "faridabad", "haryana", "ncr", "manesar", "sohna", "ballabgarh",
        "गुरुग्राम", "गुड़गांव", "फरीदाबाद", "हरियाणा", "एनसीआर", "मानेसर", "सोहना"
    ]
    return any(k in t for k in keywords)

def fetch_page(url, fallback_html=""):
    page_html, src = "", ""
    try:
        r = requests.get(url, timeout=30, headers={"User-Agent": UA})
        r.raise_for_status()
        page_html = r.text
        src = trafilatura.extract(page_html, include_tables=True) or ""
    except Exception as ex: print("Fetch error:", url, ex)
    if len(src) < MIN_SOURCE_CHARS and fallback_html:
        fallback_text = trafilatura.extract(fallback_html, include_tables=True) or re.sub(r"<[^>]+>", " ", fallback_html)
        if len(fallback_text) > len(src):
            src = fallback_text
    return src, page_html

def collect_items():
    items = []
    feeds = read_lines(FEEDS_FILE)
    print(f"DEBUG: Total feeds loaded: {len(feeds)}")
    for feed in feeds:
        d = feedparser.parse(feed, agent=UA)
        print(f"DEBUG: Feed {feed} entries: {len(d.entries)}")
        for e in d.entries:
            if not e.get("link"): continue
            title = e.get("title", "")
            if not is_local_news(title): continue
            body = e.content[0].get("value", "") if e.get("content") else e.get("summary", "")
            items.append((title, e.link, body))
    print(f"DEBUG: Total items collected: {len(items)}")
    return items

def parse_json(out):
    if not out or not isinstance(out, str): return None
    out = out.strip()
    out = re.sub(r"^```(?:json)?|```$", "", out, flags=re.M).strip()
    try: return json.loads(out)
    except: return None

def extract_json(text):
    msg = [{"role": "user", "content": PROMPT + text[:8000]}]
    try:
        r = gemini_client.chat.completions.create(model=GEMINI_MODEL, messages=msg)
        return parse_json(r.choices[0].message.content)
    except Exception as e:
        print("Gemini API Error:", e)
        return None

# ---------------- HTML DESIGN ----------------
def e(x): return H.escape(str(x or ""))

def bar(text, color):
    return f'<div style="background:{color};color:#fff;text-align:center;font-weight:700;padding:9px 8px;font-size:18px;">{e(text)}</div>'

def render_news(d, original_url):
    P = "#1EA0C3"
    out = ['<div style="font-size:17px;line-height:1.6;font-family:sans-serif;max-width:100%;">']
    
    if d.get("summary"):
        out.append(f'<div style="border:1px solid #ccc;margin-bottom:14px;border-radius:4px;overflow:hidden;">{bar("News Summary (मुख्य बातें)", P)}<p style="padding:10px 14px;margin:0;font-size:16px;">{e(d.get("summary"))}</p></div>')

    if d.get("body_sections"):
        for sec in d["body_sections"]:
            if not isinstance(sec, dict): continue
            heading = sec.get("heading", "Details")
            content = sec.get("content", [])
            items = [i for i in content if str(i).strip()]
            if not items: continue
            lis = "".join(f'<li style="margin:6px 0">{e(i)}</li>' for i in items)
            out.append(f'<div style="border:1px solid #ccc;margin-bottom:14px;border-radius:4px;overflow:hidden;">'
                       f'{bar(heading, "#6610F2")}'
                       f'<ul style="margin:0;padding:10px 12px 10px 30px;font-size:15px;line-height:1.5;">{lis}</ul></div>')

    # Source Attribution Box
    source_name = d.get("source_name", "Local Source")
    out.append(f'<div style="background:#f8f9fa;border-left:4px solid #1EA0C3;padding:10px;margin:14px 0;font-size:14px;">'
               f'<b>Source:</b> {e(source_name)} — <a href="{e(original_url)}" target="_blank" rel="noopener">Read original report</a></div>')

    # Location Tag
    if d.get("location"):
        out.append(f'<p style="font-weight:700;margin-top:10px;">Location: {e(d.get("location"))}</p>')

    out.append('</div>')
    return "".join(out)

# ---------------- WordPress Upload ----------------
def post_draft(title, content, meta_desc="", meta_kw="", original_url=""):
    data = {"title": title, "content": content, "status": "draft"}
    if CATEGORY_ID: data["categories"] = [CATEGORY_ID]
    
    # Meta + NewsArticle Schema ke liye custom fields
    data["meta"] = {
        "meta_description": meta_desc,
        "meta_keywords": meta_kw,
        "news_source_url": original_url
    }
    r = requests.post(WP_URL, auth=WP_AUTH, json=data, timeout=60)
    r.raise_for_status()
    return r.json()["link"]

# ---------------- Main ----------------
def main():
    seen = load_seen()
    done = 0
    
    for title, link, body in collect_items():
        if done >= MAX_PER_RUN: break
        if link in seen: continue
        
        src, page_html = fetch_page(link, body)
        if len(src) < MIN_SOURCE_CHARS:
            print("Skip (thin source):", link)
            seen.add(link)
            save_seen(seen)
            continue
            
        data = extract_json(src)
        if not isinstance(data, dict) or not data.get("summary"):
            print("Skipped invalid/irrelevant news:", title)
            seen.add(link)
            continue

        content = render_news(data, link)
        meta_desc = data.get("meta_description", "")
        meta_kw = ", ".join(data.get("meta_keywords", [])) if isinstance(data.get("meta_keywords"), list) else data.get("meta_keywords", "")
        
        try:
            result_link = post_draft(title, content, meta_desc, meta_kw, link)
            print("Draft created:", result_link)
            seen.add(link)
            save_seen(seen)
            done += 1
            time.sleep(5)
        except Exception as ex:
            print("WP error:", ex)
            
    save_seen(seen)
    print("Done. Drafts:", done)

if __name__ == "__main__":
    main()
