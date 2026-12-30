"""Firestore quota failures, counted once per company after SDK retries."""
import os

from google.api_core.exceptions import RetryError, TooManyRequests

LIMIT = 5
REASON = "Firestore RESOURCE_EXHAUSTED (429)"


def exhausted(error):
    while isinstance(error, RetryError):
        error = error.cause
    return isinstance(error, TooManyRequests)


def summary(message):
    print(message, flush=True)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as stream:
            print(message, file=stream)
