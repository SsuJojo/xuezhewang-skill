#!/usr/bin/env python3
import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://www.scholat.com"
LOGIN_URL = f"{BASE_URL}/login.html?source=pc"
AUTH_URL = f"{BASE_URL}/Auth.html"
COURSE_LIST_URL = f"{BASE_URL}/getCourseList.html"
HOMEWORK_LIST_URL = f"{BASE_URL}/course/S_homeworkList.html"
HOMEWORK_DETAIL_URL = f"{BASE_URL}/course/S_oneHomework.html"
HOMEWORK_ATTACHMENT_URL = f"{BASE_URL}/course/S_downloadHomeworkLink.html"
HOMEWORK_UPLOAD_URL = f"{BASE_URL}/course/S_uploadHomework.html"
WORKSPACE = Path(__file__).resolve().parents[3]
ENV_PATH = WORKSPACE / ".env"
SCRIPT_DIR = Path(__file__).resolve().parent
ENCRYPT_SCRIPT = SCRIPT_DIR / "scholat_encrypt.js"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
DEFAULT_TIMEOUT = 30
LOGIN_TIMEOUT = 60
RETRYABLE_KEYWORDS = (
    "Read timed out",
    "ConnectTimeout",
    "SSLEOFError",
    "UNEXPECTED_EOF_WHILE_READING",
    "ProxyError",
    "Remote end closed connection without response",
    "Max retries exceeded",
    "Connection aborted",
    "Connection reset",
)


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ.setdefault(key, value)


def upsert_env(path: Path, updates: dict[str, str]) -> None:
    data: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            data[key.strip()] = value.strip()
    data.update(updates)
    lines = [f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in sorted(data.items())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"missing required environment variable: {name}")
    return value


def clean_text(text: str) -> str:
    text = html.unescape(text or "")
    text = text.replace("\xa0", " ")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\r", "", text)
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def extract_between(text: str, start_pat: str, end_pat: str) -> str:
    m = re.search(start_pat + r"([\s\S]*?)" + end_pat, text, re.I)
    return m.group(1) if m else ""


def save_cache(payload: dict[str, Any]) -> None:
    cache_dir = SCRIPT_DIR.parent / "data"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "last_result.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def build_memory_hint(platform: str, course: dict[str, Any], items: list[dict[str, Any]], item_label: str = "item") -> dict[str, Any]:
    return {
        "platform": platform,
        "course": {"courseId": course.get("courseId"), "title": course.get("title")},
        "items": [
            {
                f"{item_label}Id": x.get("homeworkId") or x.get("id"),
                "title": x.get("title"),
                "status": x.get("status"),
                "deadline": x.get("deadline"),
            }
            for x in items
        ],
        "summary": f"{platform}｜{course.get('title') or ''}｜{item_label}数{len(items)}",
    }


class XuezheWangClient:
    def __init__(self) -> None:
        load_env_file(ENV_PATH)
        self.username = require_env("XUEZHEWANG_USERNAME")
        self.password = require_env("XUEZHEWANG_PASSWORD")
        self.session = self._build_session(use_env_proxy=True)
        self.proxy_fallback_used = False
        self.user_id: int | None = None

    def _build_session(self, *, use_env_proxy: bool) -> requests.Session:
        session = requests.Session()
        session.headers.update(DEFAULT_HEADERS)
        session.trust_env = use_env_proxy
        retry = Retry(
            total=2,
            connect=2,
            read=2,
            status=2,
            backoff_factor=0.8,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD", "OPTIONS"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session

    def _looks_retryable(self, exc: requests.RequestException) -> bool:
        text = repr(exc)
        return any(keyword in text for keyword in RETRYABLE_KEYWORDS)

    def _request_once(self, method: str, url: str, *, session: requests.Session, timeout: int | tuple[int, int], **kwargs: Any) -> requests.Response:
        allow_redirects = kwargs.pop("allow_redirects", True)
        return session.request(method, url, timeout=timeout, allow_redirects=allow_redirects, **kwargs)

    def _request(self, method: str, url: str, *, expect_json: bool = False, timeout: int | tuple[int, int] = DEFAULT_TIMEOUT, **kwargs: Any) -> Any:
        last_exc: requests.RequestException | None = None
        sessions = [self.session]
        if self.session.trust_env:
            sessions.append(self._build_session(use_env_proxy=False))

        for idx, session in enumerate(sessions):
            for attempt in range(3):
                try:
                    resp = self._request_once(method, url, session=session, timeout=timeout, **kwargs)
                    resp.raise_for_status()
                    if idx == 1:
                        self.session = session
                        self.proxy_fallback_used = True
                    if expect_json:
                        return resp.json()
                    return resp
                except requests.RequestException as exc:
                    last_exc = exc
                    if not self._looks_retryable(exc):
                        break
                    if idx == 1:
                        self.proxy_fallback_used = True
                    if attempt < 2:
                        time.sleep(1.2 * (attempt + 1))
                        continue
                    break

        raise RuntimeError(f"request failed for {url}: {last_exc}") from last_exc

    def _encrypt_password(self, session_value: str) -> str:
        result = subprocess.run(
            ["node", str(ENCRYPT_SCRIPT), session_value, self.password],
            capture_output=True,
            text=True,
            check=False,
            encoding="utf-8",
        )
        if result.returncode != 0:
            raise RuntimeError(f"password encryption failed: {result.stderr.strip()}")
        return result.stdout.strip()

    def login(self) -> dict[str, Any]:
        page = self._request("GET", LOGIN_URL, timeout=LOGIN_TIMEOUT).text
        m = re.search(r'var\s+session_value\s*=\s*"([0-9A-F]+)"', page)
        if not m:
            raise RuntimeError("could not find login session_value on the login page")
        session_value = m.group(1)
        encrypted = self._encrypt_password(session_value)
        form = {
            "urlBeforeLogin": "pc",
            "j_username": self.username,
            "j_password_ext": self.password,
            "j_passdec": encrypted,
            "j_service": "",
        }
        resp = self._request(
            "POST",
            AUTH_URL,
            data=form,
            headers={"Referer": LOGIN_URL, "Origin": BASE_URL, "Content-Type": "application/x-www-form-urlencoded"},
            allow_redirects=False,
            timeout=LOGIN_TIMEOUT,
        )
        next_location = resp.headers.get("Location") or resp.headers.get("location")
        if not next_location:
            if "Wrong username or password" in resp.text:
                raise RuntimeError("wrong username or password")
            if re.search(r'登录失败|验证码|error', resp.text, re.I):
                raise RuntimeError("login did not return redirect after Auth.html")
            raise RuntimeError("login redirect missing after Auth.html")
        for _ in range(6):
            if next_location.startswith("http://") or next_location.startswith("https://"):
                next_url = next_location
            else:
                next_url = urljoin(BASE_URL + "/", next_location.lstrip("/"))
            follow = self._request("GET", next_url, allow_redirects=False, timeout=LOGIN_TIMEOUT)
            new_location = follow.headers.get("Location") or follow.headers.get("location")
            if not new_location:
                break
            next_location = new_location
        cookies = self.session.cookies.get_dict()
        if not cookies.get("TGT"):
            raise RuntimeError("login did not produce TGT cookie")
        self.user_id = None
        return {"ok": True, "username": self.username, "cookie_names": sorted(cookies.keys()), "user_id": self.user_id, "proxyFallbackUsed": self.proxy_fallback_used}

    def _extract_user_id_from_homepage(self, text: str) -> int | None:
        m = re.search(r'acc_id=(\d+)', text)
        return int(m.group(1)) if m else None

    def query_courses(self) -> dict[str, Any]:
        resp = self._request("GET", COURSE_LIST_URL, params={"type": 3, "_dc": int(time.time())})
        data = json.loads(resp.content.decode("utf-8", errors="replace"))
        courses = data[0] if isinstance(data, list) and data else []
        out = []
        for c in courses:
            out.append({
                "courseId": c.get("id"),
                "title": clean_text(str(c.get("title", ""))),
                "teacher": clean_text(str(c.get("creatorName", ""))),
                "school": clean_text(str(c.get("course_school", ""))),
                "urlSlug": c.get("url"),
                "raw": c,
            })
        result = {"courses": out}
        save_cache({"kind": "courses", "fetchedAt": int(time.time()), "platform": "scholat.com", "courses": [{"courseId": c.get("courseId"), "title": c.get("title"), "teacher": c.get("teacher"), "school": c.get("school")} for c in out]})
        result["memory_hint"] = {"platform": "学者网/scholat.com", "courses": [{"courseId": c.get("courseId"), "title": c.get("title"), "teacher": c.get("teacher")} for c in out], "summary": f"学者网/scholat.com｜课程数{len(out)}"}
        return result

    def resolve_course(self) -> dict[str, Any]:
        env_id = os.environ.get("XUEZHEWANG_COURSE_ID", "").strip()
        courses = self.query_courses()["courses"]
        if env_id:
            try:
                cid = int(env_id)
            except ValueError as exc:
                raise RuntimeError(f"invalid XUEZHEWANG_COURSE_ID: {env_id}") from exc
            for course in courses:
                if int(course["courseId"]) == cid:
                    return course
            raise RuntimeError(f"course id {cid} not found; available: {self._course_choices(courses)}")
        env_name = os.environ.get("XUEZHEWANG_COURSE_NAME", "").strip()
        if env_name:
            hits = [c for c in courses if env_name.lower() in str(c.get("title", "")).lower()]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                raise RuntimeError(f"XUEZHEWANG_COURSE_NAME matched multiple courses: {self._course_choices(hits)}")
        if len(courses) == 1:
            return courses[0]
        raise RuntimeError(f"multiple courses found; set XUEZHEWANG_COURSE_ID or XUEZHEWANG_COURSE_NAME. available: {self._course_choices(courses)}")

    @staticmethod
    def _course_choices(courses: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"courseId": c.get("courseId"), "title": c.get("title"), "teacher": c.get("teacher")} for c in courses]

    def _parse_homework_rows(self, html_text: str, course_id: int) -> list[dict[str, Any]]:
        tbody = extract_between(html_text, r"<tbody[^>]*>", r"</tbody>")
        rows = re.findall(r"<tr[^>]*class=\"altrow\"[^>]*>([\s\S]*?)</tr>", tbody, re.I)
        items: list[dict[str, Any]] = []
        for row in rows:
            title_m = re.search(r'S_oneHomework\.html\?courseId=(\d+)&homeworkId=(\d+)"[^>]*title="([^"]+)"', row, re.I)
            if not title_m:
                continue
            row_course_id = int(title_m.group(1))
            homework_id = int(title_m.group(2))
            title = clean_text(title_m.group(3))
            status_m = re.search(r'border-radius:10px;[^>]*>(.*?)</span>', row, re.I)
            status = clean_text(status_m.group(1)) if status_m else ""
            teacher_m = re.search(r'target="_blank">(.*?)</a>', row, re.I)
            teacher = clean_text(teacher_m.group(1)) if teacher_m else ""
            deadline_m = re.search(r'<span style="font-size:13px;">(.*?)</span>', row, re.I)
            deadline = clean_text(deadline_m.group(1)) if deadline_m else ""
            class_m = re.search(r'showfilesend\((\d+),\s*(\d+)\)', row, re.I)
            homework_class_id = int(class_m.group(2)) if class_m else None
            submitted = "已交" in row or "按时提交" in status or "延时提交" in status
            can_submit = "提交" in row
            can_modify = "修改" in row and 'color:#aaa;">修改</span>' not in row
            review_attachment_empty = "<span style=\"color:#aaa;\">空</span>" in row
            items.append({
                "courseId": row_course_id or course_id,
                "homeworkId": homework_id,
                "homeworkClassId": homework_class_id,
                "title": title,
                "status": status,
                "teacher": teacher,
                "deadline": deadline,
                "submitted": submitted,
                "canSubmit": can_submit,
                "canModify": can_modify,
                "reviewAttachmentEmpty": review_attachment_empty,
            })
        return items

    def query_homeworks(self) -> dict[str, Any]:
        course = self.resolve_course()
        resp = self._request("GET", HOMEWORK_LIST_URL, params={"courseId": course["courseId"]})
        items = self._parse_homework_rows(resp.text, int(course["courseId"]))
        return {"course": course, "homeworks": items}

    def query_pending_homeworks(self) -> dict[str, Any]:
        data = self.query_homeworks()
        pending = [x for x in data["homeworks"] if x.get("status") == "未提交"]
        pending.sort(key=lambda x: x.get("deadline") or "")
        result = {"course": data["course"], "pendingHomeworks": pending, "suggestReminder": bool(pending)}
        save_cache({
            "kind": "pending-homeworks",
            "fetchedAt": int(time.time()),
            "platform": "scholat.com",
            "course": {"courseId": data['course'].get('courseId'), "title": data['course'].get('title')},
            "pendingHomeworks": [{"homeworkId": x.get("homeworkId"), "title": x.get("title"), "status": x.get("status"), "deadline": x.get("deadline")} for x in pending],
        })
        result["memory_hint"] = build_memory_hint("学者网/scholat.com", data["course"], pending, item_label="homework")
        return result

    def homework_detail(self, homework_id: int) -> dict[str, Any]:
        course = self.resolve_course()
        resp = self._request("GET", HOMEWORK_DETAIL_URL, params={"courseId": course["courseId"], "homeworkId": homework_id})
        text = resp.text
        title = clean_text(extract_between(text, r'<div class="notice_title">', r'</div>'))
        meta = clean_text(extract_between(text, r'<div class="notice_d">', r'</div>'))
        content_html = extract_between(text, r'<div class="notice_content"[^>]*>', r'</div>')
        requirement = clean_text(content_html)
        teacher_m = re.search(r'发布人：\s*<a[^>]*>(.*?)</a>', text, re.I)
        deadline_m = re.search(r'截止时间：\s*([0-9\-: ]+)', text, re.I)
        attachments = []
        for m in re.finditer(r'<span title="([^"]+)">.*?</span><span[^>]*>\(([^)]+)\)</span>[\s\S]*?href="S_downloadHomeworkLink\.html\?courseId=(\d+)&homeworkLinkId=(\d+)"', text, re.I):
            attachments.append({
                "filename": clean_text(m.group(1)),
                "size": clean_text(m.group(2)),
                "courseId": int(m.group(3)),
                "homeworkLinkId": int(m.group(4)),
            })
        return {
            "course": course,
            "homeworkId": homework_id,
            "title": title,
            "teacher": clean_text(teacher_m.group(1)) if teacher_m else "",
            "deadline": clean_text(deadline_m.group(1)) if deadline_m else "",
            "meta": meta,
            "requirement": requirement,
            "attachments": attachments,
        }

    def download_attachment(self, homework_link_id: int, output: str | None = None) -> dict[str, Any]:
        course = self.resolve_course()
        resp = self._request("GET", HOMEWORK_ATTACHMENT_URL, params={"courseId": course["courseId"], "homeworkLinkId": homework_link_id})
        cd = resp.headers.get("Content-Disposition", "")
        filename = None
        m = re.search(r'filename\*=UTF-8\'\'([^;]+)', cd)
        if m:
            from urllib.parse import unquote
            filename = unquote(m.group(1))
        else:
            m = re.search(r'filename="?([^";]+)"?', cd)
            if m:
                from urllib.parse import unquote
                filename = unquote(m.group(1))
        if not filename:
            filename = f"homework-attachment-{homework_link_id}.bin"
        output_path = Path(output) if output else (SCRIPT_DIR.parent / "data" / filename)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(resp.content)
        return {"course": course, "homeworkLinkId": homework_link_id, "filename": filename, "savedPath": str(output_path)}

    def _resolve_homework_for_upload(self, homework_id: int) -> dict[str, Any]:
        items = self.query_homeworks()["homeworks"]
        for item in items:
            if int(item["homeworkId"]) == int(homework_id):
                return item
        raise RuntimeError(f"homework id {homework_id} not found in the resolved course")

    def _ensure_user_id(self) -> int:
        if self.user_id:
            return self.user_id

        pages_to_try: list[str] = [f"{BASE_URL}/Phomepage.html"]
        try:
            course = self.resolve_course()
            course_id = int(course["courseId"])
            pages_to_try.extend([
                HOMEWORK_LIST_URL + f"?courseId={course_id}",
                HOMEWORK_LIST_URL + f"?courseId={course_id}&flag=1",
                HOMEWORK_LIST_URL + f"?courseId={course_id}&flag=2",
            ])
        except Exception:
            pass

        patterns = [
            r'id=["\']studentId["\']\s+value=["\'](\d+)["\']',
            r'value=["\'](\d+)["\']\s+id=["\']studentId["\']',
            r'studentId\s*[:=]\s*["\']?(\d+)',
        ]

        for url in pages_to_try:
            resp = self._request("GET", url)
            text = resp.text
            uid = self._extract_user_id_from_homepage(text)
            if uid:
                self.user_id = uid
                return uid
            for pat in patterns:
                m = re.search(pat, text, re.I)
                if m:
                    self.user_id = int(m.group(1))
                    return self.user_id

        raise RuntimeError("could not resolve student/user id after login")

    def upload_homework(self, homework_id: int, file_path: str) -> dict[str, Any]:
        homework = self._resolve_homework_for_upload(homework_id)
        course_id = int(homework["courseId"])
        homework_class_id = homework.get("homeworkClassId")
        if not homework_class_id:
            raise RuntimeError(f"homework {homework_id} does not expose homeworkClassId; cannot upload")
        student_id = self._ensure_user_id()
        path = Path(file_path)
        if not path.exists() or not path.is_file():
            raise RuntimeError(f"file does not exist: {file_path}")
        with path.open("rb") as f:
            files = {"file": (path.name, f)}
            data = {"linkSecurity": "undefined", "fileFileName": path.name}
            resp = self.session.post(
                HOMEWORK_UPLOAD_URL,
                params={
                    "courseId": course_id,
                    "studentId": student_id,
                    "homeworkId": homework_id,
                    "homeworkClassId": homework_class_id,
                },
                data=data,
                files=files,
                timeout=60,
            )
        resp.raise_for_status()
        try:
            payload = resp.json()
        except Exception as exc:
            raise RuntimeError(f"unexpected upload response: {resp.text[:500]}") from exc
        return {
            "courseId": course_id,
            "studentId": student_id,
            "homeworkId": homework_id,
            "homeworkClassId": homework_class_id,
            "filename": path.name,
            "result": payload,
            "resolvedHomework": homework,
        }


def cmd_configure(args: argparse.Namespace) -> dict[str, Any]:
    username = args.username.strip()
    password = args.password
    if not username or not password:
        raise RuntimeError("username and password are required")
    upsert_env(ENV_PATH, {
        "XUEZHEWANG_USERNAME": username,
        "XUEZHEWANG_PASSWORD": password,
    })
    return {"configured": True, "username": username, "envPath": str(ENV_PATH)}


def main() -> int:
    parser = argparse.ArgumentParser(description="xuezhewang scholat helper for the openclaw skill")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("configure", help="save username/password into workspace .env")
    p.add_argument("--username", required=True)
    p.add_argument("--password", required=True)

    sub.add_parser("login", help="test login and print sanitized info")
    sub.add_parser("courses", help="list courses")
    sub.add_parser("homeworks", help="list homeworks for the resolved course")
    sub.add_parser("pending-homeworks", help="list only unsubmitted homeworks")

    p = sub.add_parser("homework-detail", help="view one homework detail")
    p.add_argument("homework_id", type=int)

    p = sub.add_parser("download-attachment", help="download one homework attachment")
    p.add_argument("homework_link_id", type=int)
    p.add_argument("--output")

    p = sub.add_parser("submit", help="submit a homework file")
    p.add_argument("homework_id", type=int)
    p.add_argument("file_path")

    p = sub.add_parser("replace-submission", help="replace a homework submission by uploading again")
    p.add_argument("homework_id", type=int)
    p.add_argument("file_path")

    args = parser.parse_args()

    try:
        load_env_file(ENV_PATH)
        if args.command == "configure":
            output = cmd_configure(args)
        else:
            client = XuezheWangClient()
            login_result = client.login()
            if args.command == "login":
                output = login_result
            elif args.command == "courses":
                output = client.query_courses()
            elif args.command == "homeworks":
                output = client.query_homeworks()
            elif args.command == "pending-homeworks":
                output = client.query_pending_homeworks()
            elif args.command == "homework-detail":
                output = client.homework_detail(args.homework_id)
            elif args.command == "download-attachment":
                output = client.download_attachment(args.homework_link_id, output=args.output)
            elif args.command in {"submit", "replace-submission"}:
                output = client.upload_homework(args.homework_id, args.file_path)
                output["mode"] = args.command
            else:
                raise RuntimeError(f"unsupported command: {args.command}")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1

    print(json.dumps({"ok": True, "data": output}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
