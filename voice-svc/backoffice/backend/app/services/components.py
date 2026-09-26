"""Service assembly: storage + outbound clients in, the services the routes use out.

Mirrors ``backoffice/backend/bin/serve.mjs``, which built the publisher and the audition service
from the ledger and the product API client. Neither can be missing here (storage refuses to start
without a database), but an unconfigured client still only disables its path: no Fish key means
audition and voice design answer 503, and no api-svc settings means the retire guard refuses to
confirm.
"""

from dataclasses import dataclass

from app.clients.components import Clients
from app.services.voice_audition import VoiceAudition
from app.services.voice_design import VoiceDesignService
from app.services.voice_publisher import VoicePublisher
from app.storage.components import Storage


@dataclass(frozen=True)
class Services:
    publisher: VoicePublisher
    audition: VoiceAudition
    voice_design: VoiceDesignService


def build_services(storage: Storage, clients: Clients) -> Services:
    ledger = storage.voice_ledger
    return Services(
        publisher=VoicePublisher(
            ledger,
            clients.voice_svc,
            clients.api_svc,
            objects=storage.objects,
            fish_api_key=clients.fish_api_key,
        ),
        audition=VoiceAudition(ledger, clients.voice_svc, api_key=clients.fish_api_key),
        voice_design=VoiceDesignService(
            storage.voice_designs,
            ledger,
            storage.objects,
            api_key=clients.fish_api_key,
            scripts=getattr(storage, "emotion_scripts", None),
        ),
    )
