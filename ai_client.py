import os
import httpx

AIPIPE_API_KEY = os.getenv("AIPIPE_API_KEY")
STUDENT_EMAIL = os.getenv("STUDENT_EMAIL")

AIPIPE_URL = "https://aipipe.org/openai/v1/responses"


async def ask_openai(html_body, prev_answer = None, reason = None):
    """
    Calls the OpenAI Responses API using raw HTTP (no openai package).
    Sends only <body> HTML.
    """

    prompt = (
        "You are solving a data quiz.\n"
        "Below is the <body> content of the quiz page.\n"
        "Analyze the HTML to determine the question and answer it correctly.\n"
    )

    prompt += f"HTML BODY:\n{html_body}\n\n"

    if reason or prev_answer:
        prompt += f"This was your previous answer for the same question, which was wrong:\n{prev_answer}\n\nReason for being wrong: {reason}\n\nRecompute correctly and return just the answer.\n\n"

    headers = {
        "Authorization": f"Bearer {AIPIPE_API_KEY}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": "gpt-4.1-nano",
        "messages": [
            {"role": "system", "content": f"You are a helpful assistant that solves data quizzes based on the HTML body content provided by the user. You receive the raw HTML body of the quiz page and must analyze it to determine the correct answer. Always provide only the final answer without any explanations or additional text.\nIf an email is required for the answer it, use: {STUDENT_EMAIL}"},
            {"role":"user", "content": f"{prompt}"}
        ],
        "temperature": 0.3
    }

    async with httpx.AsyncClient(timeout=60) as http:
        resp = await http.post(AIPIPE_URL, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

    # The Responses API returns output text under `output_text`
    return data.get("output_text", "").strip()
