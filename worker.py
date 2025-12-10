"""

run container with -e SIM_TYPE=poll
to filter by sim type
"""

import os
import time

from dotenv import load_dotenv
from pollrunner import run as run_poll

from db import claim_sim, update_sim_status

load_dotenv()  # ensure values from .env are loaded
WORKER_ID = os.getenv("WORKER_ID", "worker-1")
SIM_TYPE = os.getenv("SIM_TYPE")
POLL_INTERVAL = 10  # seconds


def main():
    print(f"[{WORKER_ID}] starting up...")
    while True:
        job = claim_sim(worker_id=WORKER_ID, sim_type=SIM_TYPE)
        if job is None:
            # print('... [debug] no job found, waiting')
            time.sleep(POLL_INTERVAL)
            continue
        id = job['id']
        type = job['type']
        print(f"claimed sim {id} ({type})")
        try:
            match type:
                case 'poll':
                    run_poll(job)
                case _:
                    update_sim_status(
                        id=id,
                        status='failed',
                        error_msg=f'Unknown simulation type: {type}'
                    )
            # mark_done(job["id"], result=None)
        except Exception as e:
            update_sim_status(id=id, status='failed', error_msg=str(e))


if __name__ == "__main__":
    main()
