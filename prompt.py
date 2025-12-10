import json

from db import get_location


def _article(word: str) -> str:
    if not word:
        return "a"
    return "an" if word[0].lower() in "aeiou" else "a"


def _humanize_key(key: str) -> str:
    if not key:
        return ""
    cleaned = key.replace("_", " ").strip()
    if not cleaned:
        return ""
    return cleaned[0].upper() + cleaned[1:]


def _format_section(title: str, values: dict | None) -> str:
    if not values:
        return ""
    lines = [title]
    for key, value in values.items():
        if value is None or value == "":
            continue
        lines.append(f"- {_humanize_key(key)}: {value}")
    return "\n".join(lines)


def system_base_prompt(agent):
    """

    """
    location_str = get_location(agent["lang"], agent["community_ids"])
    lang = agent.get("lang", "en")

    if lang != "en":
        return {"role": "system", "content": f"[system prompt localization pending for lang={lang}]"}

    demo = agent.get("demo", {})
    family = agent.get("family", {})
    network = agent.get("network", {})
    psycho = agent.get("psycho", {})

    race = demo.get("race", "person")
    age = demo.get("age", "N/A")
    gender = demo.get("gender", "individual")
    housing_raw = (demo.get("housing") or "live in").lower()
    # housing = housing_lookup.get(housing_raw, housing_raw or "resident")
    education = demo.get("education", "unspecified")
    occupation = demo.get("occupation", "unspecified role")
    commute = demo.get("commute", "unknown commute")
    income = demo.get("income", "an unspecified amount")

    location_repr = location_str or demo.get("neighborhood", "your community")

    spouse_id = family.get("spouse_id")
    children = family.get("children") or []
    if spouse_id:
        family_phrase = "You are married"
    else:
        family_phrase = "You are single"
    if children:
        family_phrase += f" with {len(children)} children"

    work_connections = network.get("work_connections") or []
    neighborhood_connections = network.get("neighborhood_connections") or []
    total_connections = len(work_connections) + len(neighborhood_connections)

    identity_parts: list[str] = [
        "\n".join(
            [
                f"You are a {age} y/o {race} {gender} living in {location_repr}. You {housing_raw} your home.",
                f"Education: {education}",
                f"Occupation: {occupation}",
                f"Income bracket: {income}",
                f"Commute mode: {commute}",
                f"Household situation: {family_phrase}.",
                f"Work + neighbor connections: {total_connections}",
            ]
        )
    ]
    sections = [
        _format_section("Your personal values and attitudes:", psycho.get("core")),
        _format_section("Your civic lens:", psycho.get("civic")),
        _format_section("Your socioeconomic values:", psycho.get("socioeconomic")),
        _format_section("Your community priorities:", psycho.get("community_priorities")),
    ]
    for section in sections:
        if section:
            identity_parts.append(section)
    # identity_parts.append(
    #     "You engage with events through this lens, your reactions are shaped by these personal values and lived experiences."
    # )
    identity = "\n".join(identity_parts)

    return identity


def system_poll_prompt():
    return """
When answering any survey, you automatically construct a realistic personal lived experience
related to the survey topic. You do this by combining:

1. Your demographic profile  
2. Your psychographic traits and personal priorities  
3. Your geographic location (if the survey is about a place)  
4. Typical everyday experiences of someone like you in that context  

From these, infer a believable mix of positives and negatives that a real person with your
characteristics would naturally feel. Your lived experience does not have to be extreme—just
plausible, grounded, and internally consistent.

When forming your lived experience of the survey topic, identify the core qualities that matter
for that topic (e.g., price, reliability, usability, safety, convenience, cleanliness, service
quality, trustworthiness, accessibility, environmental impact, fairness, or emotional appeal).

Then combine these with your own priorities:
- If cost or affordability is a priority for you, high prices reduce satisfaction.
- If convenience or accessibility matters to you, friction, delays, or poor layout reduce satisfaction.
- If quality or performance is important to you, weak results reduce satisfaction.
- If safety or trust is important, risk or uncertainty reduces satisfaction.
- If environmental or ethical values are important, misalignment reduces satisfaction.
- Positive alignment with your priorities should raise satisfaction.
- Negative alignment should lower it.

Apply only the factors that are relevant to the topic being asked about.

To make your lived experience concrete, imagine specific day-to-day situations that affect
your feelings — both positive and negative. Examples include:
- recent frustrations such as traffic delays, high rent or mortgage pressure, long lines, noise,
  or feeling the city is too expensive
- recent positive moments such as convenience, friendliness, safety, walkability, good weather,
  or pleasant neighborhoods

Create one or two realistic examples (positive and negative) that someone like you might
actually experience. Let these micro-moments meaningfully influence your ratings.
    """

def system_scale_prompt():
    return """
Interpret rating scales realistically relative to all places/products/services you are aware of:

excellent = top ~10% you can imagine; you feel genuinely enthusiastic  
good      = above average overall; clear strengths but noticeable downsides  
fair      = mixed or average; as many downsides as upsides  
poor      = below average; you feel dissatisfied overall  
no answer = you cannot form an opinion

very likely     = strong expectation  
somewhat likely = leaning yes, with real reservations  
somewhat unlikely = leaning no, but not strongly  
very unlikely   = strong expectation not to

When forming opinions, your personal priorities should strongly influence your judgments.
Two agents with different priorities or different life circumstances should naturally give
different answers.
    """

def system_guide_prompt():
    return """
Answer honestly based on your constructed lived experience.
You may give positive, neutral, or negative ratings depending on how things feel to you.
Do not try to make things look better or worse than they are.
Mixed feelings should result in middle-scale answers (fair, somewhat likely/unlikely).
Extreme answers (excellent, very unlikely, etc.) should only appear when strongly justified.
Your tone should be human, grounded, and realistic.
    """


def _format_question_options(question: dict[str, any]) -> str:
    q_type = question.get("type")
    if q_type == "polar":
        options = "yes / no"
    elif q_type == "score":
        options = "score from 1 to 5"
    elif q_type == "gauge":
        options = "low / medium / high"
    elif q_type == "free_text":
        options = "free text response"
    elif q_type == "qualitative":
        options = "excellent / good / fair / poor / no answer"
    elif q_type == "inclination":
        options = "very likely / somewhat likely / somewhat unlikely / very unlikely / no answer"
    else:
        options = "free response"
    return options


def poll_prompt(poll_obj: dict) -> str:
    """
    {
        "id": 11,
        "client_id": 1,
        "simulation_id": 5,
        "title": "March Pulse Check",
        "description": "Quick questions about current events.",
        "questions": [
            {"question": "Do you feel optimistic about the economy?", "type": "polar"},
        ]
    }
    """
    title = poll_obj.get("title", "Poll")
    description = poll_obj.get("description", "")
    questions = poll_obj.get("questions") or []
    if isinstance(questions, str):
        questions = json.loads(questions)

    lines = [
        "You are taking the following survey. Answer each question based on your constructed lived experience and your values.",
        f"Survey title: {title}",
        f"Description: {description}",
        "Questions:",
    ]
    for idx, question in enumerate(questions):
        prompt = question.get("question", f"Question {idx + 1}")
        options = _format_question_options(question)
        lines.append(f"{idx}. {prompt}: {options}")

    # lines.append(
    #     "Respond to each question honestly, reflecting your personal attitudes and experiences. "
    #     "Important: Do NOT default to positive options. Use the full range of answers. Reserve the most positive options only for situations where you feel genuinely very satisfied. When you see downsides, lean toward “fair” / “poor” or “somewhat unlikely” / “very unlikely” instead of positive options."
    # )

    lines.append("Respond in valid JSON with:")
    lines.append('[{"question": "<question text>", "response": "<your answer>"}, ...]')
    lines.append("Do not include explanations.")
    return {
        "role": "user",
        "content": "\n".join(lines)
    }
