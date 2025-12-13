import os
import re
import json
import time
import asyncio
from typing import Dict
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, Request, HTTPException

from ai_client import ask_openai

app = FastAPI()

STUDENT_SECRET = os.getenv("STUDENT_SECRET")
STUDENT_EMAIL = os.getenv("STUDENT_EMAIL")

# Evaluation constants
EVAL_API = "https://tds-llm-analysis.s-anand.net/submit"
EVAL_URL = "https://tds-llm-analysis.s-anand.net/project2"

# Global state
CURRENT_QUIZ_URL = None
SOLVER_RUNNING = False


# ---------------------------
# Helpers
# ---------------------------

async def fetch_html(url: str) -> str:
    print(f"[FETCH] Fetching HTML from: {url}")
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.get(url)
        r.raise_for_status()
        print(f"[FETCH] HTML fetched successfully ({len(r.text)} bytes)")
        return r.text


def extract_body(html: str) -> str:
    print("[PARSE] Extracting <body> from HTML")
    m = re.search(r"<body[^>]*>(.*?)</body>", html, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1) if m else html


def extract_submit_url(body_html: str, page_url: str) -> str:
    """
    Extract submit URL from human-readable HTML instructions.
    Example path in HTML: /project2-uv
    """
    print("[PARSE] Extracting submit URL from body")

    # Match paths like /project2-uv, /project2-xyz, etc.
    m = re.search(r'/project2-[a-zA-Z0-9\-]+', body_html)
    if not m:
        raise ValueError("Submit URL path not found in HTML body.")

    submit_path = m.group(0)

    parsed = urlparse(page_url)
    submit_url = f"{parsed.scheme}://{parsed.netloc}{submit_path}"

    print(f"[PARSE] Submit URL constructed: {submit_url}")
    return submit_url


async def post_answer(url: str, payload: dict) -> Dict:
    print(f"[SUBMIT] Posting answer to: {url}")
    print(f"[SUBMIT] Payload: {payload}")
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, json=payload)
        r.raise_for_status()
        resp = r.json()
        print(f"[SUBMIT] Response received: {resp}")
        return resp


# ---------------------------
# Auto-start solver
# ---------------------------

async def auto_start_solver():
    global SOLVER_RUNNING

    await asyncio.sleep(0.5)

    if SOLVER_RUNNING:
        print("[AUTO] Solver already running")
        return

    if not CURRENT_QUIZ_URL:
        print("[AUTO] No quiz URL available")
        return

    SOLVER_RUNNING = True
    print("[AUTO] Resuming quiz from stored URL")

    payload = {
        "email": STUDENT_EMAIL,
        "secret": STUDENT_SECRET,
        "url": CURRENT_QUIZ_URL
    }

    await solve_quiz(payload)

    SOLVER_RUNNING = False
    print("[AUTO] Solver finished")


# ---------------------------
# Startup hook
# ---------------------------

@app.on_event("startup")
async def initial_submission():
    global CURRENT_QUIZ_URL

    print("[STARTUP] API is starting up")

    if not STUDENT_EMAIL or not STUDENT_SECRET:
        print("[STARTUP] Missing STUDENT_EMAIL or STUDENT_SECRET")
        return

    payload = {
        "email": STUDENT_EMAIL,
        "secret": STUDENT_SECRET,
        "url": EVAL_URL,
        "answer": 1
    }

    print("[STARTUP] Sending initial submission:")
    print(payload)

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(EVAL_API, json=payload)
            resp.raise_for_status()
            data = resp.json()

            print("[STARTUP] Initial submission response:", data)

            CURRENT_QUIZ_URL = data.get("url")

            if CURRENT_QUIZ_URL:
                print("[STARTUP] Stored quiz URL:", CURRENT_QUIZ_URL)
                asyncio.create_task(auto_start_solver())
            else:
                print("[STARTUP] No quiz URL returned")

    except Exception as e:
        print("[STARTUP] Initial submission failed:", str(e))


# ---------------------------
# Main solver logic
# ---------------------------

async def solve_quiz(payload: dict):
    print(f"[SOLVER] Starting solver with payload: {payload}")

    start = time.time()
    url = payload["url"]
    attempts = 0

    email = payload["email"]
    secret = payload["secret"]

    while True:
        if time.time() - start > 180:
            print("[TIMEOUT] Solver exceeded 3 minutes")
            return {"correct": False, "reason": "Timeout exceeded 3 minutes."}

        print(f"[SOLVER] Current quiz URL: {url}")
        print(f"[SOLVER] Attempt number: {attempts + 1}")

        raw_html = await fetch_html(url)
        body_html = extract_body(raw_html)
        submit_url = extract_submit_url(body_html, url)

        # Ask AI
        if attempts == 0:
            print("[AI] Generating first answer")
            answer_raw = await ask_openai(body_html)
        else:
            print("[AI] Regenerating answer using reason")
            answer_raw = await ask_openai(
                body_html,
                prev_answer=answer,
                reason=reason
            )

        print(f"[AI] Raw AI response: {answer_raw}")

        # Parse answer
        try:
            answer = json.loads(answer_raw)
        except:
            try:
                answer = float(answer_raw.strip())
            except:
                answer = answer_raw.strip()

        print(f"[AI] Parsed answer: {answer}")

        attempts += 1

        submit_payload = {
            "email": email,
            "secret": secret,
            "url": url,
            "answer": answer
        }

        response = await post_answer(submit_url, submit_payload)

        correct = response.get("correct", False)
        reason = response.get("reason")
        next_url = response.get("url")

        if correct:
            print("[RESULT] ✅ Answer is CORRECT")
            if next_url:
                print(f"[RESULT] Moving to next quiz URL: {next_url}")
                url = next_url
                attempts = 0
                continue
            print("[RESULT] Quiz finished successfully")
            return response

        print("[RESULT] ❌ Answer is INCORRECT")
        print(f"[RESULT] Reason: {reason}")
        print(f"[RESULT] Next URL (if any): {next_url}")

        if attempts == 1 and reason:
            print("[RETRY] Retrying same quiz using reason")
            continue

        if attempts >= 2:
            if next_url:
                print("[SKIP] Skipping to next quiz URL")
                url = next_url
                attempts = 0
                continue
            print("[END] No more retries or URLs available")
            return response


# ---------------------------
# FastAPI endpoint
# ---------------------------

@app.post("/solve")
async def solve(request: Request):
    global CURRENT_QUIZ_URL

    print("[API] /solve endpoint hit")

    body = None
    try:
        body = await request.json()
        print("[API] JSON received:", body)
    except:
        print("[API] No JSON body received")

    if not body:
        if not CURRENT_QUIZ_URL:
            raise HTTPException(status_code=400, detail="No quiz URL available")

        payload = {
            "email": STUDENT_EMAIL,
            "secret": STUDENT_SECRET,
            "url": CURRENT_QUIZ_URL
        }

        print("[API] Resuming solver with stored quiz URL")
        return await solve_quiz(payload)

    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON")

    for field in ("email", "secret", "url"):
        if field not in body:
            raise HTTPException(status_code=400, detail=f"Missing field: {field}")

    if body["secret"] != STUDENT_SECRET:
        raise HTTPException(status_code=403, detail="Invalid secret")

    CURRENT_QUIZ_URL = body["url"]
    print("[API] Payload validated, starting solver")

    return await solve_quiz(body)
