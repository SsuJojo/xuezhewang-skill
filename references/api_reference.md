# 学者网 API / 页面解析参考

## constants
- base url: `https://www.scholat.com`
- login page: `GET /login.html?source=pc`
- auth bootstrap: `POST /Auth.html`
- security redirect: `GET /j_security_check`
- course list: `GET /getCourseList.html?type=3`
- homework list: `GET /course/S_homeworkList.html?courseId=<id>[&flag=2]`
- homework detail: `GET /course/S_oneHomework.html?courseId=<id>&homeworkId=<id>`
- attachment download: `GET /course/S_downloadHomeworkLink.html?courseId=<id>&homeworkLinkId=<id>`
- upload: `POST /course/S_uploadHomework.html?courseId=<id>&studentId=<id>&homeworkId=<id>&homeworkClassId=<id>`

## credentials
- env vars:
  - `XUEZHEWANG_USERNAME`
  - `XUEZHEWANG_PASSWORD`
  - optional `XUEZHEWANG_COURSE_ID`
  - optional `XUEZHEWANG_COURSE_NAME`

## observed login flow from HAR
1. open `GET /login.html?source=pc`
2. parse the inline JS variable named `session_value`
3. browser encrypts the plaintext password with `strEnc(password, session_value, "userc", "pfir")`
4. submit `POST /Auth.html` with form body:
   - `urlBeforeLogin=pc`
   - `j_username=<username>`
   - `j_password_ext=<plaintext password>`
   - `j_passdec=<encrypted password>`
   - `j_service=`
5. server responds `302` to `/j_security_check?...`
6. follow redirect to `/loginForward.jsp`
7. follow redirect to `/AuthCookie.html`
8. receive auth cookies including `TGT`

## observed course list response
`GET /getCourseList.html?type=3&_dc=<ts>` returns JSON text shaped like:

```json
[[{ "id": 708, "title": "面向对象程序设计（c++）", "creatorName": "李老师" }], []]
```

The first array contains enrolled courses. Important fields seen in HAR:
- `id`
- `title`
- `creatorName`
- `course_school`
- `url`

## homework list page
`GET /course/S_homeworkList.html?courseId=708`

Observed rows contain:
- status badge text, for example `未提交`, `按时提交`
- homework title link `S_oneHomework.html?courseId=708&homeworkId=38322`
- teacher name
- deadline date in the row
- action area containing:
  - `作业要求`
  - `提交` or `已交`
  - `修改`
  - `showfilesend(<homeworkId>, <homeworkClassId>)`

Observed filters:
- default page: all visible homework rows
- `flag=2`: page still showed pending entries in the HAR sample
- `flag=1`: sample returned `暂无课程作业！`

Implementation note: do not trust flag semantics blindly; parse row statuses from HTML.

## homework detail page
`GET /course/S_oneHomework.html?courseId=708&homeworkId=38322`

Observed fields:
- title in `.notice_title`
- teacher + deadline in `.notice_d`
- requirement HTML in `.notice_content`
- attachments block with file name and size
- download link shape:
  - `S_downloadHomeworkLink.html?courseId=708&homeworkLinkId=19679`

## upload endpoint
Observed request:

```http
POST /course/S_uploadHomework.html?courseId=708&studentId=470158&homeworkId=38322&homeworkClassId=68510
Content-Type: multipart/form-data
```

Multipart fields seen in HAR:
- `linkSecurity=undefined`
- `file=<binary>`
- `fileFileName=<original filename>`

Observed JSON-like response is a list of uploaded submission records, for example:
- `homeworkId`
- `homeworkclassId`
- `studentId`
- `title`
- `uploadDate`
- `url`
- `isExpired`

## parser notes
- The helper script also maintains a local structured cache file at `data/homework_cache.json` after successful course/homework fetches. Use it as a machine-readable snapshot, but still write the human-meaningful routing summary into memory files from the model side.
- This site is HTML-first; the skill should parse HTML pages into structured JSON instead of exposing raw markup by default.
- Use regex / stdlib parsers conservatively and preserve IDs exactly as observed.
- For submission and replacement, reuse the same upload endpoint after resolving the `homeworkClassId` from the homework list page row.
- For “未提交作业”, derive it from parsed status text (`未提交`) instead of depending only on `flag`.
- If an attachment response uses `Content-Disposition`, prefer that filename; otherwise fall back to the detail page attachment name or the caller-provided output path.
