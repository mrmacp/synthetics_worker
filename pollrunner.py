"""Runner for poll jobs"""

from ast import Pass
from concurrent.futures import ThreadPoolExecutor
from groq import Groq
from db import (
    add_poll_results,
    get_agents_by_filter,
    get_poll_by_simulation_id,
    get_poll_result,
    get_population_by_simulation_id,
    update_sim_status,
)
from prompt import poll_prompt, system_base_prompt, system_guide_prompt, system_poll_prompt, system_scale_prompt
from utils import RateLimiter, TokenLimiter, clean_json_string
from ai import groqai

import json
import os
import time
import numpy as np


AI_CLIENT = Groq(api_key=os.getenv("GROQ_KEY"))
CHARS_PER_TOKEN = 4
COMPLETION_TOKEN_BUFFER = 256


def run(job):
    print("... processing poll:", job)
    # retrieve db objects
    sim_id = job['id']
    pop_obj = get_population_by_simulation_id(sim_id)
    poll_obj = get_poll_by_simulation_id(sim_id)
    # gather agents
    pop_filter = {'geo': pop_obj['geo'], 'demo': pop_obj['demo']}
    agents = get_agents_by_filter(pop_filter)
    # run poll simulation
    poll = Poll(workers=5)
    start = time.time()
    poll.run(job, poll_obj, agents)
    # call make_job_done()
    print("... poll done in", time.time() - start)

    return


def summarize_poll_results(simulation_id: int, poll_id: int) -> dict:
    """Return poll results normalized as percentages per answer choice."""
    row = get_poll_result(simulation_id, poll_id)
    if not row or not row.get("results"):
        return {}

    raw_results = row["results"]
    if isinstance(raw_results, str):
        try:
            parsed = json.loads(raw_results)
        except json.JSONDecodeError:
            return {}
    else:
        parsed = raw_results

    summary: dict[int | str, dict[str, float | str]] = {}
    for key, entry in parsed.items():
        try:
            question_idx: int | str = int(key)
        except (TypeError, ValueError):
            question_idx = key

        count = entry.get("count") or 0
        summary_entry: dict[str, float | str] = {
            "question": entry.get("question", ""),
            "type": entry.get("type", ""),
        }

        for metric_key, value in entry.items():
            if metric_key in {"question", "type", "count"}:
                continue
            try:
                numeric_value = float(value)
            except (TypeError, ValueError):
                # Preserve non-numeric values as-is
                summary_entry[metric_key] = value
                continue

            if count > 0:
                summary_entry[metric_key] = numeric_value / count
            else:
                summary_entry[metric_key] = 0.0

        summary[question_idx] = summary_entry

    return summary


def _estimate_tokens(messages: list[dict]) -> int:
    """Heuristic to approximate token usage from message history."""
    total_chars = 0
    for message in messages:
        content = message.get("content", "")
        if isinstance(content, str):
            total_chars += len(content)
        else:
            total_chars += len(json.dumps(content))
    estimated = max(1, total_chars // CHARS_PER_TOKEN)
    return estimated


"""

class Poll:

  (copy parts from class Speech)
  (poll is one tick, no need to do loop)
  (store agent responses in the loop (agent_mem))

"""



class Poll:
    """Poll simulation timeline."""

    def __init__(
        self,
        workers: int = 4,
        req_per_minute: int = 1000,
        tokens_per_minute: int = 300_000,
    ):
        self.workers = workers
        self.agent_mem = {}
        self.questionnaire = {}
        self.results = {}
        self.rate_limiter = RateLimiter(req_per_minute, per_seconds=60)
        self.token_limiter = TokenLimiter(tokens_per_minute)

    def run(self, job, questionnaire, agents):
        sim_id = job['id']
        self.questionnaire = questionnaire
        update_sim_status(sim_id, 'running')
        # Initialize agents memory
        for agent in agents:
            # construct system prompt
            # sys_base_prom = system_base_prompt(agent)
            # sys_poll_prom = system_poll_prompt()
            sys_content = system_base_prompt(agent) + '\n'
            sys_content += system_poll_prompt() + '\n'
            sys_content += system_scale_prompt() + '\n'
            sys_content += system_guide_prompt() + '\n'
            sys_prom = {
                "role": "system",
                "content": sys_content
            }
            mem = [sys_prom]
            # TODO: memoy injection here
            self.agent_mem[agent['id']] = {'meta': agent, 'mem': mem}
        # Prepare results
        questions = questionnaire.get("questions") or []
        if isinstance(questions, str):
            questions = json.loads(questions)
        for i, q in enumerate(questions):
            question = q['question']
            typo = q['type']
            self.results[i] = {'question': question, 'count': 0, 'type': typo}
            if typo == 'polar':
                # TODO: encapsulate
                self.results[i]['yes'] = 0
                self.results[i]['no'] = 0
            elif typo == 'qualitative':
                # TODO: encapsulate
                self.results[i]['excellent'] = 0
                self.results[i]['good'] = 0
                self.results[i]['fair'] = 0
                self.results[i]['poor'] = 0
                self.results[i]['no answer'] = 0
            elif typo == 'inclination':
                # TODO: encapsulate
                self.results[i]['very likely'] = 0
                self.results[i]['somewhat likely'] = 0
                self.results[i]['somewhat unlikely'] = 0
                self.results[i]['very unlikely'] = 0
                self.results[i]['no answer'] = 0
            # TODO: rest of the answer types
            # elif typo == 'score':
            # elif typo = 'gauge':
            # elif typo == 'free':
        # Process exposures in parallel
        self._process_exposures()
        # Store results
        add_poll_results(sim_id, questionnaire['id'], self.results)
        update_sim_status(sim_id, 'finished')

    def _process_exposures(self):
        """Process LLM exposures in parallel and update agent states."""
        q_prompt = poll_prompt(self.questionnaire)
        questions = self.questionnaire["questions"]
        if isinstance(questions, str):
            questions = json.loads(questions)
        # PROD =====================================================================
        # with ThreadPoolExecutor(max_workers=self.workers) as executor:
        #     futures = []
        #     q_prompt = poll_prompt(self.questionnaire)
        #     for agent_id, agent in self.agent_mem.items():
        #         agent["mem"].append(q_prompt)
        #         prompt_token_estimate = _estimate_tokens(agent["mem"]) + COMPLETION_TOKEN_BUFFER
        #         self.token_limiter.acquire(prompt_token_estimate)
        #         self.rate_limiter.acquire()
        #         future = executor.submit(call_llm, agent)
        #         futures.append((agent_id, future))
        #         # DB heartbeat
        #     # count = 0
        #     for (agent_id, future) in futures:
        #         llm_response = future.result()
        #         # get answers
        #         for i, resp in enumerate(llm_response):
        #             # import pdb; pdb.set_trace()
        #             # resp = llm_response[i]
        #             # TODO: validate if it's the same question text 
        #             #       (just in case some questions are optional)
        #             self.results[i]['count'] += 1
        #             if questions[i]['type'] == "score":
        #                 self.results[i]['sum'] += int(resp['response'])
        #             elif questions[i]['type'] in ("polar", "qualitative", "inclination"):
        #                 if resp['response'].lower() not in self.results[i]:
        #                     print(f"... error in {i}: response {resp['response'].lower()} not in {self.results[i]}" ) 
        #                     continue
        #                 self.results[i][resp['response'].lower()] += 1
        #             # TODO: the rest of the answer types
        #         # add response to agent's memory
        #         self.agent_mem[agent_id]['mem'].append(
        #             {'role': 'assistant', 'content': llm_response}
        #         )

        # DEV =====================================================================
        for agent_id, agent in self.agent_mem.items():
            agent["mem"].append(q_prompt)
            llm_response = call_llm(agent)
            # get answers
            for i, resp in enumerate(llm_response):
                # import pdb; pdb.set_trace()
                # resp = llm_response[i]
                # TODO: validate if it's the same question text 
                #       (just in case some questions are optional)
                self.results[i]['count'] += 1
                if questions[i]['type'] == "polar":
                    if resp['response'].lower() == 'yes':
                        self.results[i]['sum'] += 1
                elif questions[i]['type'] == "score":
                    self.results[i]['sum'] += int(resp['response'])
                elif questions[i]['type'] in ("qualitative", "inclination"):
                    self.results[i][resp['response'].lower()] += 1
                # TODO: the rest of the answer types
            # add response to agent's memory
            agent["mem"].append({'role': 'assistant', 'content': llm_response})

        # TODO: store agent mem in agent mem table - modify table and store the thread in a JSON field
        return


def call_llm(agent):
    """Make the LLM call, return the response"""
    start = time.time()
    rng = np.random.default_rng()
    print('... processing llm', agent['meta']['name'])
    out = None
    messages = agent['mem']
    out_default = {
        0: {'question': 'N/A', 'response': None}
    }
    max_attempts = 5
    delay_seconds = 2
    for attempt in range(1, max_attempts + 1):
        # LLM function has its own wrapper for retries
        outr = groqai(
            client=AI_CLIENT, messages=messages, temperature=0.8
        )
        try:
            # outr_clean = clean_json_string(outr)
            out = json.loads(outr)
            import pdb; pdb.set_trace()
            break
        except Exception as exc:
            print(f"JSON from LLM error (attempt {attempt}/{max_attempts}); retrying in {delay_seconds}s.", exc)
            print(outr)
            time.sleep(delay_seconds)
            delay_seconds *= 2
    if out is None:
        out = out_default

    # Update thread
    agent['mem'].append({'role': 'assistant', 'content':  outr})
    # print("... LLM took:", time.time() - start)
    # print("-" * 48)
    return out


# Debugger
if __name__ == '__main__':
    test = {'id': 8, 'client_id': 1, 'user_id': 1}
    run(test)
    print(summarize_poll_results(8, 8))
