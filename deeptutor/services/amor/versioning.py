AMOR_ALGORITHM_VERSION = "amor-local-readonly-v1"
PRODUCTION_AUTO_ROUTING_ALLOWED = False


def amor_version_metadata():
    return {
        "algorithm_version": AMOR_ALGORITHM_VERSION,
        "production_auto_routing_allowed": PRODUCTION_AUTO_ROUTING_ALLOWED,
        "implementation": "local_catalog_filter",
        "zero_paid_model_calls": True,
    }
