from types import SimpleNamespace

import pytest
from google.auth.exceptions import GoogleAuthError

from app.config import get_settings
from app.services import analytics_credentials as credentials

PROVIDER = 'projects/000000000000/locations/global/workloadIdentityPools/doki-admin-analytics/providers/aws-backoffice'
ACCOUNT = 'dashboard-analytics-reader@example-gcp-project.iam.gserviceaccount.com'


def test_federation_uses_only_fixed_google_endpoints_and_approved_audience(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, 'analytics_workload_provider', PROVIDER)
    monkeypatch.setattr(settings, 'analytics_service_account', ACCOUNT)
    monkeypatch.setattr(credentials, 'EcsCredentialsSupplier', lambda: object())
    seen = {}
    monkeypatch.setattr(credentials.aws, 'Credentials', lambda **kw: seen.update(kw) or seen)
    result = credentials.analytics_credentials()
    assert result['audience'] == '//iam.googleapis.com/' + PROVIDER
    assert result['service_account_impersonation_url'] == f'https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{ACCOUNT}:generateAccessToken'
    assert result['scopes'] == ['https://www.googleapis.com/auth/bigquery']


@pytest.mark.parametrize('provider,account', [
    (PROVIDER, 'someone@other-project.iam.gserviceaccount.com'),
    ('https://untrusted.invalid/credentials', ACCOUNT),
    (PROVIDER, ''), ('', ACCOUNT),
])
def test_invalid_federation_config_never_fetches_credentials(monkeypatch, provider, account):
    settings = get_settings()
    monkeypatch.setattr(settings, 'analytics_workload_provider', provider)
    monkeypatch.setattr(settings, 'analytics_service_account', account)
    monkeypatch.setattr(credentials, 'EcsCredentialsSupplier', lambda: pytest.fail('Invalid endpoint reached supplier'))
    with pytest.raises(GoogleAuthError):
        credentials.analytics_credentials()


def test_ecs_supplier_uses_frozen_rotating_credentials(monkeypatch):
    values = iter([('a1','s1','t1'), ('a2','s2','t2')])
    def freeze():
        a,s,t = next(values)
        return SimpleNamespace(access_key=a, secret_key=s, token=t)
    session = SimpleNamespace(region_name='ap-northeast-2', get_credentials=lambda: SimpleNamespace(get_frozen_credentials=freeze))
    monkeypatch.setattr(credentials.boto3, 'Session', lambda **kw: session)
    supplier = credentials.EcsCredentialsSupplier()
    assert supplier.get_aws_region(None, None) == 'ap-northeast-2'
    assert supplier.get_aws_security_credentials(None, None).session_token == 't1'
    assert supplier.get_aws_security_credentials(None, None).session_token == 't2'
    session.get_credentials = lambda: None
    with pytest.raises(GoogleAuthError): supplier.get_aws_security_credentials(None, None)
