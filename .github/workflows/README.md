# Workflows

- **[ci.yml](ci.yml)**: tres jobs, `lint` (`ruff check`, `ruff format --check` y `basedpyright`), `test` (`pytest` con cobertura de `src/`, que falla por debajo del umbral `fail_under` de `pyproject.toml`) y `security` (`bandit` como SAST, que falla con severidad media o alta, y `pip-audit` sobre `uv.lock`, que falla con cualquier vulnerabilidad conocida) en cada pull request a `main`. Corre en máquinas de GitHub, nunca en el servidor.
- **[deploy-main.yml](deploy-main.yml)**: en cada push a `main` vuelve a pasar `ci.yml` y, si pasa, el runner self-hosted del servidor actualiza su copia del repo al commit probado y ejecuta, en el paso *Build, health checks and rollback*, [`../scripts/post_deploy.sh`](../scripts/post_deploy.sh), que lanza `make up` y comprueba `/health/server/live`, `/health/worker` y `/health/model` (los dos últimos con el `API_TOKEN` del `.env` del servidor, que no se escribe en el log) y espera hasta 2 minutos a que respondan 200. Si `make up` o las comprobaciones fallan y la versión nueva no cambia `alembic/versions/`, vuelve al commit anterior (`git reset --hard`), ejecuta `make up` y repite las comprobaciones; si trae migraciones, no hace rollback y decide el humano. Si la API rechaza el token (401), tampoco hay rollback. En ambos casos el run termina en rojo. Tras un rollback `main` local queda detrás de `origin/main`, y el siguiente despliegue avanza con `--ff-only`; el commit malo se corrige con un PR nuevo. También se puede lanzar a mano desde la pestaña Actions (solo despliega desde `main`).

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
