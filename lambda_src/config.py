import os
from dataclasses import dataclass
from functools import lru_cache

import boto3


@dataclass
class RuntimeConfig:
  project_name: str
  environment: str
  heuristic_grey_zone_low: float
  heuristic_grey_zone_high: float
  llm_enabled: bool
  llm_provider: str
  llm_timeout_ms: int
  llm_max_retries: int
  openai_api_key: str


def _str_to_bool(value: str) -> bool:
  return value.lower() in {"1", "true", "yes", "y"}


@lru_cache(maxsize=1)
def get_runtime_config() -> RuntimeConfig:
  """
  Load configuration from SSM Parameter Store once per Lambda runtime.

  This uses environment variables for base paths and the SSM parameter name
  for the OpenAI API key.
  """
  project_name = os.environ.get("PROJECT_NAME", "vala-comment-quality")
  environment = os.environ.get("ENVIRONMENT", "dev")
  base_path = f"/{project_name}/{environment}"

  ssm = boto3.client("ssm")

  param_names = [
    f"{base_path}/heuristic/grey_zone_low",
    f"{base_path}/heuristic/grey_zone_high",
    f"{base_path}/llm/enabled",
    f"{base_path}/llm/provider",
    f"{base_path}/llm/timeout_ms",
    f"{base_path}/llm/max_retries",
  ]

  response = ssm.get_parameters(Names=param_names, WithDecryption=True)
  values = {p["Name"]: p["Value"] for p in response.get("Parameters", [])}

  def get_param(suffix: str, default: str) -> str:
    name = f"{base_path}/{suffix}"
    return values.get(name, default)

  grey_zone_low = float(get_param("heuristic/grey_zone_low", "0.4"))
  grey_zone_high = float(get_param("heuristic/grey_zone_high", "0.7"))

  llm_enabled = _str_to_bool(get_param("llm/enabled", "true"))
  llm_provider = get_param("llm/provider", "openai")
  llm_timeout_ms = int(get_param("llm/timeout_ms", "200"))
  llm_max_retries = int(get_param("llm/max_retries", "2"))

  # OpenAI API key is stored in a separate SSM SecureString parameter.
  api_key_param_name = os.environ.get(
    "OPENAI_API_KEY_SSM_PARAM_NAME",
    "/vala/comment-quality/openai/api_key",
  )
  api_key_param = ssm.get_parameter(Name=api_key_param_name, WithDecryption=True)
  openai_api_key = api_key_param["Parameter"]["Value"]

  return RuntimeConfig(
    project_name=project_name,
    environment=environment,
    heuristic_grey_zone_low=grey_zone_low,
    heuristic_grey_zone_high=grey_zone_high,
    llm_enabled=llm_enabled,
    llm_provider=llm_provider,
    llm_timeout_ms=llm_timeout_ms,
    llm_max_retries=llm_max_retries,
    openai_api_key=openai_api_key,
  )


