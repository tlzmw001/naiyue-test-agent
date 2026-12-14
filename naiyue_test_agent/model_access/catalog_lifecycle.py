"""Close SDK clients created by a model catalog without logging credentials."""

import asyncio
import logging
import httpx

from langchain_openai import ChatOpenAI
from langchain_anthropic import ChatAnthropic
from langchain_ollama import ChatOllama

from .http_observation import install_http_hooks, close_http_observation, client_token
from .network import client_options


logger = logging.getLogger(__name__)


def prepare_owned_clients(models, owned, *, http_options=None, network=None, observe_http=True):
    seen = set()
    for model in models:
        if id(model) in seen:
            continue
        seen.add(id(model))
        if isinstance(model, ChatOllama):
            for name, asynchronous in (('_async_client', True), ('_client', False)):
                sdk = getattr(model, name)
                original = sdk._client
                owned.append((original, asynchronous))
                options = client_options(str(original.base_url), network)
                if options:
                    sdk = type(sdk)(host=str(original.base_url), headers=original.headers,
                        timeout=original.timeout, follow_redirects=original.follow_redirects, **options)
                    setattr(model, name, sdk)
                    owned.append((sdk._client, asynchronous))
                # The SDK can import OLLAMA_API_KEY for any host. Our Ollama
                # provider has no credential; the Runner adds its own per request.
                sdk._client.headers.pop('authorization', None)
                if observe_http:
                    install_http_hooks(sdk._client, asynchronous=asynchronous)
            continue
        if isinstance(model, ChatOpenAI):
            sync, asynchronous = model.root_client, model.root_async_client
            proxy = model.openai_proxy
            transport_module = httpx
        elif isinstance(model, ChatAnthropic):
            import httpx2
            sync, asynchronous = model._client, model._async_client
            proxy = model.anthropic_proxy
            transport_module = httpx2
        else:
            continue
        options = {'timeout': sync.timeout}
        if proxy:
            options['proxy'] = proxy
        options.update(client_options(str(sync.base_url), network,
            http_module=transport_module, native_proxy=proxy))
        if http_options:options.update(http_options)
        sync_http = transport_module.Client(**options)
        owned.append((sync_http, False))
        async_http = transport_module.AsyncClient(**options)
        owned.append((async_http, True))
        if observe_http:
            install_http_hooks(sync_http, asynchronous=False)
            install_http_hooks(async_http, asynchronous=True)
        sync = sync.with_options(http_client=sync_http)
        asynchronous = asynchronous.with_options(http_client=async_http)
        if isinstance(model, ChatOpenAI):
            model.root_client, model.root_async_client = sync, asynchronous
            model.client, model.async_client = sync.chat.completions, asynchronous.chat.completions
        else:
            # These are cached SDK properties in the pinned LangChain adapter.
            model.__dict__['_client'], model.__dict__['_async_client'] = sync, asynchronous


async def aclose_models(clients):
    seen, primary = set(), None
    for client, asynchronous in clients:
        if id(client) in seen:
            continue
        seen.add(id(client))
        close_http_observation(client)
        try:
            if asynchronous:
                await client.aclose()
            else:
                await asyncio.to_thread(client.close)
        except Exception as error:
            logger.error('model_client_close_failed error_type=%s', type(error).__name__)
            primary = primary or error
    if primary is not None:
        raise primary


def model_http_tokens(model):
    if isinstance(model, ChatOpenAI):
        clients = (model.root_client._client, model.root_async_client._client)
    elif isinstance(model, (ChatAnthropic, ChatOllama)):
        clients = (model._client._client, model._async_client._client)
    else:
        return ()
    tokens = tuple(client_token(client) for client in clients)
    return tokens if all(token is not None for token in tokens) else ()
