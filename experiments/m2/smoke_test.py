
import os

from dotenv import load_dotenv
from rlm import RLM

# Load API credentials from .env
load_dotenv()

# Initialize the official RLM
rlm = RLM(
    backend="openrouter",
    backend_kwargs={
        "api_key": os.getenv("OPENROUTER_API_KEY"),
        "model_name": "openai/gpt-5-nano",
    },
    environment="local",
    max_iterations=5,
    max_depth=1,
    verbose=True,
    experimental_spec_ptc=False,
)

# Small, controlled test dataset
context = """
Product ID: 101, Name: Keyboard, Stock: 20
Product ID: 102, Name: Mouse, Stock: 15
Product ID: 103, Name: Monitor, Stock: 8
"""

# Ask the root model to find a specific record
result = rlm.completion(
    context,
    root_prompt=(
        "Using Python in the REPL, find the product with ID 102 "
        "and report its name and stock quantity."
    ),
)

print("\nFinal response:", result.response)
print("Execution time:", result.execution_time)
