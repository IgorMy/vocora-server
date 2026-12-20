# Workflows

- **[ci.yml](ci.yml)**: `ruff check`, `ruff format --check`, `basedpyright`, `pytest` con cobertura de `src/` (falla por debajo del umbral `fail_under` de `pyproject.toml`), `bandit` (SAST, falla con severidad media o alta) y `pip-audit` sobre `uv.lock` (falla con cualquier vulnerabilidad conocida) en cada pull request a `main`. Corre en máquinas de GitHub, nunca en el servidor.
- **[deploy-main.yml](deploy-main.yml)**: en cada push a `main` vuelve a pasar `ci.yml` y, si pasa, el runner self-hosted del servidor actualiza su copia del repo al commit probado y ejecuta `make up`. También se puede lanzar a mano desde la pestaña Actions (solo despliega desde `main`).

## Preparar el servidor (una vez)

1. Clonar el repo en el servidor, crear el `.env` a partir de `.env.example` y descargar el modelo (`make download_model`). El `.env` se queda en el servidor y no pasa por GitHub.
2. GitHub → Settings → Actions → Runners → *New self-hosted runner*. Instalarlo en el servidor con el label `vocora-home` y dejarlo como servicio (`sudo ./svc.sh install && sudo ./svc.sh start`). El usuario del runner tiene que poder usar `docker`.
3. GitHub → Settings → Environments → crear `production`, limitado a la rama `main`, con la variable `DEPLOY_PATH` = ruta absoluta de la copia del repo en el servidor.
4. GitHub → Settings → Actions → General → *Require approval for all external contributors*, porque el repo es público.

La copia del servidor tiene que estar en `main` y sin cambios sin commitear; si no, el deploy se aborta.

## Configuración en GitHub

**Variables** (Settings → Environments → `production` → Environment variables):

- `DEPLOY_PATH`: ruta absoluta de la copia del repo en el servidor. Ejemplo: `/home/<usuario>/GitHub/vocora-server`.

**Secrets:** ninguno. El runner corre en el propio servidor y las credenciales están en su `.env`.

**Otros valores que los workflows esperan:**

- Environment `production`, limitado a la rama `main`.
- Runner self-hosted con el label `vocora-home`.
