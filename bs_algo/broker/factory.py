from bs_algo.broker.angel_client import AngelClient
from bs_algo.broker.exness_client import ExnessClient

def get_broker_client(broker_type: str = "angel"):
    """Returns the appropriate broker client instance based on the type."""
    if broker_type and (broker_type.lower() == "mt5" or broker_type.lower() == "exness"):
        return ExnessClient()
    return AngelClient()
