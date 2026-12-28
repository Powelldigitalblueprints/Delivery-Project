from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings
from app.core.database import Base
from app.modules.admin import models as admin_models  # noqa: F401
from app.modules.claims import models as claim_models  # noqa: F401
from app.modules.courier import models as courier_models  # noqa: F401
from app.modules.customers import models as customer_models  # noqa: F401
from app.modules.deliveries import models as delivery_models  # noqa: F401
from app.modules.dispatch import models as dispatch_models  # noqa: F401
from app.modules.identity import models as identity_models  # noqa: F401
from app.modules.identity import notifications as notification_models  # noqa: F401
from app.modules.jobs import models as job_models  # noqa: F401
from app.modules.merchants import models as merchant_models  # noqa: F401
from app.modules.money import models as money_models  # noqa: F401
from app.modules.push import models as push_models  # noqa: F401
from app.modules.riders import models as rider_models  # noqa: F401
from app.modules.tracking import models as tracking_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
