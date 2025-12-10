import json
import time
import random


def groqai(client, messages, model='llama-3.3-70b-versatile', temperature=0.7, retries=10):
    """
    meta-llama/llama-4-scout-17b-16e-instruct  # Vision-capable
    openai/gpt-oss-20b
    llama-3.3-70b-versatile
    """
    # time.sleep(0.8)  # give the endpoint a breather
    last_err = None

    for attempt in range(0, retries):
        try:
            seed = random.randint(1, 1000000)
            response = client.chat.completions.create(
                # model="llama-3.3-70b-versatile",  # Their optimized 70B
                # model='llama-3.1-8b-instant',
                seed=seed,
                model=model,
                messages=messages,  # Same format as Together
                # max_tokens=400,
                temperature=temperature
            )
            # print(response.headers)
            # Access response the same way
            outp = response.choices[0].message.content
            if outp.startswith("```json"):
                outp = outp.lstrip("```json").rstrip("```")
            if outp.startswith("```"):
                outp = outp.lstrip("```").rstrip("```")
            return outp
        except Exception as err:
            last_err = err
            if attempt == retries:
                print(f"[groqai] final failure after {retries} retries: {err}")
                print(json.dumps(messages, indent=2))
                raise
            delay = (attempt + 1) * 2
            print(f"[groqai] error on attempt {attempt}/{retries}: {err} => retrying in {delay:.1f}s")
            time.sleep(delay)
    raise last_err