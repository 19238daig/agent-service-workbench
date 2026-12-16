from urllib.parse import urlsplit


def validate_local_endpoint(value):
    import os,sys
    parsed=urlsplit(value)
    hosts={'127.0.0.1','localhost'}
    if sys.platform=='linux' and (os.getenv('SMART_CS_WORKER_CONTAINER')=='1' or os.getenv('SMART_CS_APP_CONTAINER')=='1'):
        hosts.add('host.docker.internal')
    if parsed.scheme!='http' or parsed.hostname not in hosts or parsed.username is not None or parsed.password is not None:
        raise ValueError('Local model endpoints must use credential-free loopback HTTP')
    if parsed.port is None or not 1<=parsed.port<=65535 or parsed.path not in {'','/'} or parsed.query or parsed.fragment:
        raise ValueError('Local model endpoints require a port and no path/query/fragment')
    return value.rstrip('/')


def validate_remote_api_url(value):
    """Validate an opt-in HTTPS base URL for remote embedding/rerank APIs."""
    if not isinstance(value,str) or not value.strip() or any(char.isspace() for char in value):
        raise ValueError('Remote API URL must be a non-empty URL without whitespace')
    parsed=urlsplit(value.strip())
    hosts={'127.0.0.1','localhost'}
    if parsed.scheme not in {'http','https'} or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or '*' in value:
        raise ValueError('Remote API URL must be an HTTPS base URL without credentials, query or wildcard')
    if parsed.scheme!='https' and parsed.hostname not in hosts:
        raise ValueError('Remote API URL must use HTTPS')
    try:port=parsed.port
    except ValueError:raise ValueError('Remote API port is invalid') from None
    if port is not None and not 1<=port<=65535:
        raise ValueError('Remote API port is invalid')
    return value.strip().rstrip('/')
