# Licencias de terceros

Resumen generado por `scripts/third_party_licenses.py` a partir de
`lyricgen/backend/requirements.lock` y `lyricgen/frontend/package-lock.json`.
Sirve para la due diligence. No reemplaza una opinión legal.

`rvfc-polyfill` (GPL-3.0) no está en el árbol de producción. `jassub` 2.5.38
está vendido en `lyricgen/frontend/vendor/jassub` e importa `rvfc-stub`
(MIT, código original, `lyricgen/frontend/vendor/rvfc-stub`). En navegadores
con `requestVideoFrameCallback` nativo el stub no cambia el método.

La expresión SPDX de jassub incluye `(FTL OR GPL-2.0-or-later)` por FreeType.
Esa cláusula es una alternativa: este proyecto usa la opción FTL, no la GPL.
El runtime de jassub sigue siendo LGPL-2.1-or-later.

ffmpeg y libass se instalan con apt en las imágenes y no figuran en estos
manifiestos.

## Copyleft

### LGPL

- `jassub` 2.5.38 (Frontend) — LGPL-2.1-or-later AND (FTL OR GPL-2.0-or-later) AND MIT AND MIT-Modern-Variant AND ISC AND NTP AND Zlib AND BSL-1.0
- `psycopg2-binary` 2.9.13 (Python) — GNU Library or Lesser General Public License (LGPL)
- `soxr` 1.2.0 (Python) — LGPL-2.1-or-later

### GPL y AGPL

- Ninguno.

## Python (140 paquetes)

| Paquete | Versión | Licencia |
|---|---|---|
| accelerate | 1.16.0 | Apache Software License |
| alembic | 1.20.1 | MIT |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| async-timeout | 5.0.1 | Apache Software License |
| audioop-lts | 0.2.2 | PSF-2.0 |
| audioread | 3.1.0 | MIT |
| bcrypt | 4.0.1 | Apache Software License |
| boto3 | 1.35.0 | Apache Software License |
| botocore | 1.35.99 | Apache Software License |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| cloudpickle | 3.1.3 | BSD-3-Clause |
| colorama | 0.4.6 | BSD License |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| decorator | 4.4.2 | BSD License |
| deprecated | 1.3.1 | MIT License |
| distro | 1.9.0 | Apache Software License |
| fakeredis | 2.26.2 | BSD License |
| fastapi | 0.141.1 | MIT |
| filelock | 4.3.3 | MIT |
| fsspec | 2026.9.0 | BSD-3-Clause |
| google-api-core | 2.45.0 | Apache Software License |
| google-api-python-client | 2.203.0 | Apache Software License |
| google-auth | 2.63.3 | Apache Software License |
| google-auth-httplib2 | 0.4.4 | Apache Software License |
| google-genai | 1.75.0 | Apache-2.0 |
| googleapis-common-protos | 1.76.0 | Apache-2.0 |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.8.0 | Apache-2.0 |
| httpcore | 1.0.9 | BSD-3-Clause |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httplib2 | 0.32.1 | MIT License |
| httptools | 0.9.0 | MIT |
| httpx | 0.29.0 | BSD-3-Clause |
| httpx2 | 2.18.1 | BSD-3-Clause |
| httpx2-jsfetch | 1.0 | BSD-3-Clause |
| huggingface-hub | 2.6.0 | Apache Software License |
| idna | 3.21 | BSD-3-Clause |
| imageio | 2.38.2 | BSD-2-Clause |
| imageio-ffmpeg | 0.8.2 | BSD License |
| jinja2 | 3.1.6 | BSD License |
| jiter | 0.19.0 | MIT |
| jmespath | 1.1.0 | MIT License |
| joblib | 1.6.0 | BSD-3-Clause |
| kernels | 0.19.3 | Apache-2.0 |
| lazy-loader | 0.6 | BSD-3-Clause |
| librosa | 0.10.2 | ISC License (ISCL) |
| limits | 5.8.0 | MIT |
| llvmlite | 0.50.0 | BSD-2-Clause AND Apache-2.0 WITH LLVM-exception |
| mako | 1.4.3 | MIT |
| markdown-it-py | 4.3.0 | MIT License |
| markupsafe | 3.0.4 | BSD-3-Clause |
| mdurl | 0.1.2 | MIT License |
| more-itertools | 11.2.1 | MIT |
| moviepy | 1.0.3 | MIT License |
| mpmath | 1.3.0 | BSD License |
| msgpack | 1.2.4 | Apache-2.0 |
| narwhals | 2.30.0 | MIT |
| networkx | 3.6.1 | BSD-3-Clause |
| numba | 0.68.1 | BSD License |
| numpy | 1.26.4 | BSD License |
| openai | 1.109.1 | Apache Software License |
| openai-whisper | 20250625 | MIT |
| opentelemetry-api | 1.46.1 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| passlib | 1.9.6 | BSD-3-Clause |
| peft | 0.20.0 | Apache Software License |
| pillow | 13.0.0 | MIT-CMU |
| platformdirs | 4.14.9 | MIT |
| pooch | 1.9.0 | BSD-3-Clause |
| proglog | 0.1.12 | MIT |
| proto-plus | 1.29.0 | Apache Software License |
| protobuf | 7.36.2 | 3-Clause BSD License |
| psutil | 6.1.1 | BSD License |
| psycopg2-binary | 2.9.13 | GNU Library or Lesser General Public License (LGPL) |
| pyasn1 | 0.6.5 | BSD-2-Clause |
| pyasn1-modules | 0.4.2 | BSD License |
| pycparser | 3.12 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pyjwt | 2.15.1 | MIT |
| pyparsing | 3.3.3 | MIT |
| python-dateutil | 2.9.0.post0 | Apache Software License; BSD License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-multipart | 0.0.32 | Apache-2.0 |
| pyyaml | 6.0.4 | MIT License |
| redis | 5.0.8 | MIT License |
| regex | 2026.12.6 | Apache-2.0 AND CNRI-Python |
| replicate | 1.0.7 | Apache License Version 2.0, January 2004 http://www.apache.org/licenses/ TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION 1. Definitions. "License"  |
| requests | 2.34.2 | Apache Software License |
| rich | 15.0.0 | MIT License |
| rq | 1.16.2 | BSD License |
| s3transfer | 0.10.4 | Apache Software License |
| safetensors | 0.8.0 | Apache Software License |
| scikit-learn | 1.9.1 | BSD-3-Clause |
| scipy | 1.17.1 | BSD License |
| sentry-sdk | 2.69.1 | MIT |
| setuptools | 84.2.1 | MIT |
| shellingham | 1.5.4 | ISC License (ISCL) |
| six | 1.17.0 | MIT License |
| slowapi | 0.1.9 | MIT License |
| sniffio | 1.3.1 | Apache Software License; MIT License |
| sortedcontainers | 2.4.0 | Apache Software License |
| soundfile | 0.13.1 | BSD License |
| soxr | 1.2.0 | LGPL-2.1-or-later |
| sqlalchemy | 2.0.59 | MIT |
| stable-ts | 2.19.1 | MIT |
| standard-aifc | 3.13.0 | Python Software Foundation License |
| standard-chunk | 3.13.0 | Python Software Foundation License |
| standard-sunau | 3.13.0 | Python Software Foundation License |
| starlette | 1.6.0 | BSD-3-Clause |
| stripe | 8.11.1 | MIT License |
| sympy | 1.14.0 | BSD License |
| tenacity | 9.1.4 | Apache Software License |
| threadpoolctl | 3.8.0 | BSD-3-Clause |
| tiktoken | 0.14.0 | MIT License Copyright (c) 2022 OpenAI, Shantanu Jain Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associate |
| tokenizers | 0.23.3 | Apache Software License |
| tomlkit | 0.15.3 | MIT |
| torch | 2.13.0 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND MIT |
| torchaudio | 2.11.1 | BSD License |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| transformers | 5.27.1 | Apache 2.0 License |
| triton | 3.9.0 | MIT |
| truststore | 0.10.5 | MIT |
| typer | 0.29.3 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| uritemplate | 4.2.0 | BSD 3-Clause OR Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| uvicorn | 0.34.0 | BSD License |
| uvloop | 0.23.0 | Apache Software License; MIT License |
| watchfiles | 1.3.0 | MIT License |
| websockets | 16.1.1 | BSD-3-Clause |
| wrapt | 2.5.2 | BSD-2-Clause |

## Frontend de producción (79 paquetes)

| Paquete | Versión | Licencia |
|---|---|---|
| abslink | 1.3.1 | Apache-2.0 |
| browser | 10.55.0 | MIT |
| browser-utils | 10.55.0 | MIT |
| clsx | 2.1.1 | MIT |
| cookie | 1.1.1 | MIT |
| core | 1.7.5 | MIT |
| core | 10.55.0 | MIT |
| csstype | 3.2.3 | MIT |
| d3-array | 3.2.2 | MIT |
| d3-array | 3.2.4 | ISC |
| d3-color | 3.1.0 | ISC |
| d3-color | 3.1.3 | MIT |
| d3-ease | 3.0.1 | BSD-3-Clause |
| d3-ease | 3.0.2 | MIT |
| d3-format | 3.1.2 | ISC |
| d3-interpolate | 3.0.1 | ISC |
| d3-interpolate | 3.0.4 | MIT |
| d3-path | 3.1.0 | ISC |
| d3-path | 3.1.1 | MIT |
| d3-scale | 4.0.2 | ISC |
| d3-scale | 4.0.9 | MIT |
| d3-shape | 3.1.8 | MIT |
| d3-shape | 3.2.0 | ISC |
| d3-time | 3.0.4 | MIT |
| d3-time | 3.1.0 | ISC |
| d3-time-format | 4.1.0 | ISC |
| d3-timer | 3.0.1 | ISC |
| d3-timer | 3.0.2 | MIT |
| decimal.js-light | 2.5.1 | MIT |
| deep-equal | 0.4.1 | MIT |
| deepmerge | 3.2.1 | MIT |
| dom | 1.7.6 | MIT |
| edge | 1.3.3 | Apache-2.0 |
| es-toolkit | 1.47.1 | MIT |
| eventemitter3 | 5.0.4 | MIT |
| feedback | 10.55.0 | MIT |
| hooks | 0.11.0 | MIT |
| immer | 10.2.0 | MIT |
| immer | 11.1.8 | MIT |
| internmap | 2.0.3 | ISC |
| is-lite | 2.0.0 | MIT |
| jassub | 2.5.38 | LGPL-2.1-or-later AND (FTL OR GPL-2.0-or-later) AND MIT AND MIT-Modern-Variant AND ISC AND NTP AND Zlib AND BSL-1.0 |
| js-tokens | 4.0.0 | MIT |
| lfa-ponyfill | 1.1.1 | MIT |
| loose-envify | 1.4.0 | MIT |
| prop-types | 15.7.15 | MIT |
| react | 10.55.0 | MIT |
| react | 18.3.1 | MIT |
| react | 18.3.28 | MIT |
| react-dom | 18.3.1 | MIT |
| react-dom | 2.1.8 | MIT |
| react-innertext | 1.1.5 | MIT |
| react-is | 17.0.2 | MIT |
| react-joyride | 3.1.0 | MIT |
| react-redux | 9.3.0 | MIT |
| react-router | 7.18.7 | MIT |
| react-router-dom | 7.18.7 | MIT |
| recharts | 3.8.1 | MIT |
| redux | 5.0.1 | MIT |
| redux-thunk | 3.1.0 | MIT |
| replay | 10.55.0 | MIT |
| replay-canvas | 10.55.0 | MIT |
| reselect | 5.1.1 | MIT |
| rvfc-stub | 1.0.0 | MIT |
| scheduler | 0.23.2 | MIT |
| scroll | 3.0.1 | MIT |
| scrollparent | 2.1.0 | ISC |
| set-cookie-parser | 2.7.3 | MIT |
| spec | 1.1.0 | MIT |
| throughput | 1.0.2 | MIT |
| tiny-invariant | 1.3.3 | MIT |
| toolkit | 2.12.0 | MIT |
| type-fest | 4.41.0 | (MIT OR CC0-1.0) |
| types | 0.2.2 | MIT |
| use-sync-external-store | 0.0.6 | MIT |
| use-sync-external-store | 1.6.0 | MIT |
| utils | 0.2.11 | MIT |
| utils | 0.3.0 | MIT |
| victory-vendor | 37.3.6 | MIT AND ISC |

## Regenerar

```bash
python3 scripts/third_party_licenses.py
```
