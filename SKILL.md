---
name: xuezhewang-apis
description: convert 学者网（scholat.com）course homework flows into ai-callable capabilities for chinese requests about 学者网作业、未提交作业、作业要求、作业附件、提交作业、修改已提交作业、作业提醒建议。 use this skill when the user asks to view 学者网 assignments, list pending assignments, inspect one homework requirement, download its attachments, submit homework files, or replace an existing submission. this skill asks for username/password only when not configured, stores credentials in workspace .env, keeps sensitive values inside the helper script, resolves courseId/homeworkId dynamically, and returns natural-language chinese summaries.
---

# scholat 学者网作业 skill

Use this skill to turn the 学者网学生作业流程 into reliable AI actions.

## Core capabilities

1. Ask for username and password when not configured, then write them to `workspace/.env` through the helper script.
2. Log in to 学者网 with the website's real browser flow.
3. Query the student's course list.
4. Query all homeworks for the resolved course.
5. Query only unsubmitted homeworks for the resolved course.
6. Query one homework's detailed requirement text and attachment list.
7. Download one homework attachment to a local path.
8. Submit a homework file.
9. Replace an existing homework submission by uploading a new file again.
10. Suggest reminder setup when pending homework exists or the user asks for reminder advice.

## Fixed constants

- Base URL: `https://www.scholat.com`
- Login page: `/login.html?source=pc`
- Course list endpoint: `/getCourseList.html?type=3`
- Homework list page: `/course/S_homeworkList.html`
- Homework detail page: `/course/S_oneHomework.html`
- Homework attachment download: `/course/S_downloadHomeworkLink.html`
- Homework upload: `/course/S_uploadHomework.html`

## Credential and course resolution

### Credentials

The helper script manages sensitive values.

1. If `XUEZHEWANG_USERNAME` and `XUEZHEWANG_PASSWORD` exist, use them.
2. Otherwise ask the user for username and password.
3. Configure them by running:
   - `python scripts/xuezhewang_api.py configure --username <username> --password <password>`
4. Do not echo the password in user-facing replies.
5. Do not read or print `.env` back to the user.

### Course resolution

Do NOT hard-code a course id. Resolve it at runtime:

1. If `XUEZHEWANG_COURSE_ID` is set, use it.
2. Else if `XUEZHEWANG_COURSE_NAME` is set, pick the unique course whose title contains that substring.
3. Else if the account only has 1 course, use that course.
4. Else: fail with a clear error listing available courses.

## Workflow

Follow these steps in order.

1. Read the request and map it to one of these intents:
   - **配置学者网账号 / 设置学者网登录** → `configure`
   - **查看学者网课程 / 列出课程** → `courses`
   - **查看学者网作业 / 列出作业** → `homeworks`
   - **列出未提交作业 / 哪些没交** → `pending-homeworks`
   - **查看某个作业要求 / 查看附件** → `homework-detail <homework_id>`
   - **下载某个作业附件** → `download-attachment <homework_link_id> [--output <path>]`
   - **提交作业** → `submit <homework_id> <file_path>`
   - **修改已提交作业 / 替换提交文件** → `replace-submission <homework_id> <file_path>`

2. Run the helper script:
   - `python scripts/xuezhewang_api.py configure --username <username> --password <password>`
   - `python scripts/xuezhewang_api.py courses`
   - `python scripts/xuezhewang_api.py homeworks`
   - `python scripts/xuezhewang_api.py pending-homeworks`
   - `python scripts/xuezhewang_api.py homework-detail <homework_id>`
   - `python scripts/xuezhewang_api.py download-attachment <homework_link_id> --output <path>`
   - `python scripts/xuezhewang_api.py submit <homework_id> <file_path>`
   - `python scripts/xuezhewang_api.py replace-submission <homework_id> <file_path>`

3. If the user asks for homeworks and the course binding is uncertain, run `courses` first. If multiple courses exist, ask the user which one, or tell them to set `XUEZHEWANG_COURSE_ID` / `XUEZHEWANG_COURSE_NAME`.

4. Read the JSON result and summarize it in natural Chinese:
   - For courses: mention course title, teacher, school, course id, and whether multiple courses need disambiguation.
   - For homeworks: mention homework title, homework id, status, deadline, submission action, and whether reminder setup is recommended.
   - For pending homeworks: prioritize deadline ordering, and explicitly advise the user to set reminders.
   - For homework detail: mention title, teacher, deadline, requirement text, and attachment names / link ids.
   - For attachment downloads: mention saved local path and original filename.
   - For submit / replace-submission: mention homework title or id, uploaded filename, server return status, and whether the operation appears to be overdue.

5. Keep the chat output quiet:
   - Do NOT narrate internal execution steps such as “继续查询”, “开始读取”, “整理结果”.
   - Default to no process narration at all; just return the final answer once the result is ready.
   - If a progress message is helpful because the request takes time, send only one short Chinese message: `正在查询...`
   - Do not send multiple progress updates for the same request unless the user explicitly asks for step-by-step status.
   - Do not mention script paths, cookies, machine-id material, encryption internals, or tool names in the user-facing reply unless the user explicitly asks.

7. Keep secrets safe:
   - Never reveal `XUEZHEWANG_PASSWORD`.
   - Never print the stored credentials or raw cookie jar.
   - If login fails, report the error briefly and suggest reconfiguring the account.

## Output rules

- Default to concise natural Chinese.
- Prefer a single final answer with no execution transcript.
- If a temporary status line is needed, use only: `正在查询...`
- Only return raw JSON when the user explicitly asks for raw output.
- If a field is missing, say that the platform response did not include it.
- Preserve homework ids / course ids / attachment link ids exactly as fetched.
- When pending homework exists, actively recommend setting reminders.

## Helper script

Resolve the script path relative to this skill directory and use the actual file at `scripts/xuezhewang_api.py` for all current API calls. It automatically:
- reads `XUEZHEWANG_USERNAME` and `XUEZHEWANG_PASSWORD`
- performs the login flow by reading the login page's dynamic session key and browser-side password encryption logic
- stores only credentials in `workspace/.env`
- keeps runtime cookies inside the script session
- parses HTML into structured JSON
- uploads homework files with multipart form data
- prints JSON

See `references/api_reference.md` for endpoint details and parser notes.
ault to concise natural Chinese.
- Prefer a single final answer with no execution transcript.
- If a temporary status line is needed, use only: `正在查询...`
- Only return raw JSON when the user explicitly asks for raw output.
- If a field is missing, say that the platform response did not include it.
- Preserve homework ids / course ids / attachment link ids exactly as fetched.
- When pending homework exists, actively recommend setting reminders.

## Helper script

Resolve the script path relative to this skill directory and use the actual file at `scripts/xuezhewang_api.py` for all current API calls. It automatically:
- reads `XUEZHEWANG_USERNAME` and `XUEZHEWANG_PASSWORD`
- performs the login flow by reading the login page's dynamic session key and browser-side password encryption logic
- stores only credentials in `workspace/.env`
- keeps runtime cookies inside the script session
- parses HTML into structured JSON
- uploads homework files with multipart form data
- prints JSON

See `references/api_reference.md` for endpoint details and parser notes.
