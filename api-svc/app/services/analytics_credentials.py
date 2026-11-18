"""Keyless AWS ECS -> Google credentials; local development may use ADC."""

import os
import re

import boto3
from botocore.exceptions import BotoCoreError
from google.auth import aws
from google.auth.exceptions import GoogleAuthError

from app.config import get_settings


class EcsCredentialsSupplier(aws.AwsSecurityCredentialsSupplier):
    def __init__(self):
        self.session = boto3.Session(region_name=os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION"))

    def get_aws_region(self, context, request):
        region = self.session.region_name
        if not region:
            raise GoogleAuthError("AWS region is unavailable")
        return region

    def get_aws_security_credentials(self, context, request):
        try:
            credentials = self.session.get_credentials()
            if credentials is None:
                raise GoogleAuthError("AWS workload credentials are unavailable")
            # One consistent snapshot, including ECS automatic credential rotation.
            frozen = credentials.get_frozen_credentials()
            return aws.AwsSecurityCredentials(frozen.access_key, frozen.secret_key, frozen.token)
        except BotoCoreError:
            raise GoogleAuthError("AWS workload credentials are unavailable") from None


def analytics_credentials():
    settings = get_settings()
    provider = settings.analytics_workload_provider
    account = settings.analytics_service_account
    if not provider and not account:
        return None  # Explicit local ADC support; no FCM credentials are read.
    if not re.fullmatch(r"projects/[0-9]+/locations/global/workloadIdentityPools/[a-z0-9-]+/providers/[a-z0-9-]+", provider):
        raise GoogleAuthError("Invalid analytics workload provider")
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@" + re.escape(settings.analytics_bigquery_project) + r"\.iam\.gserviceaccount\.com", account):
        raise GoogleAuthError("Invalid analytics service account")
    return aws.Credentials(
        audience="//iam.googleapis.com/" + provider,
        subject_token_type="urn:ietf:params:aws:token-type:aws4_request",
        service_account_impersonation_url=f"https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/{account}:generateAccessToken",
        aws_security_credentials_supplier=EcsCredentialsSupplier(),
        scopes=["https://www.googleapis.com/auth/bigquery"],
    )
