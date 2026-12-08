from azure.storage.blob import BlobServiceClient


def check_azurite_ready(connection_string: str, timeout: float = 2.0) -> tuple[bool, str]:
    """Check whether Azurite Blob Service is reachable."""
    try:
        client = BlobServiceClient.from_connection_string(
            connection_string,
            connection_timeout=timeout,
            read_timeout=timeout,
        )
        client.get_account_information(timeout=timeout)
        return True, "ok"
    except Exception as exc:
        return False, str(exc)
