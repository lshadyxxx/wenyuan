"""Local deployment recovery: python -m app.modules.accounts.cli reset-admin"""
import argparse
import getpass
from pathlib import Path
from datetime import UTC, datetime
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session
from app.core.config import Settings
from app.modules.accounts.models import Account, LoginSession
from app.modules.accounts.passwords import hash_password
from app.api.v1.accounts.schemas import validate_password
from app.modules.conversations.models import QASession, Message
from app.modules.qa.models import RunEvent
from app.modules.qa.service import ACTIVE
from app.modules.accounts.service import cancel


def main():
    parser = argparse.ArgumentParser(description='恢复唯一管理员密码；不会创建额外管理员')
    parser.add_argument('command', choices=['reset-admin'])
    parser.add_argument('--password-file', type=Path, help='从本机 UTF-8 文件读取临时密码；密码不出现在命令参数中')
    args = parser.parse_args()
    if args.password_file:
        try:
            with args.password_file.open('rb') as stream:
                password = stream.read(1025).decode('utf-8').removesuffix('\n').removesuffix('\r')
        except (OSError, UnicodeError):
            parser.error('无法读取 UTF-8 密码文件')
    else:
        password = getpass.getpass('新的临时密码（12～128 字符）：')
        if password != getpass.getpass('再次输入：'):
            parser.error('两次密码不一致')
    try:
        validate_password(password)
    except ValueError as error:
        parser.error(str(error))
    encoded = hash_password(password)
    settings = Settings()
    engine = create_engine(settings.database_url.replace('+aiosqlite', '+pysqlite'))
    try:
        with Session(engine) as db, db.begin():
            admin = db.scalar(select(Account).where(Account.role == 'admin').with_for_update())
            if admin is None:
                parser.error('管理员尚未创建，请使用首次部署配置启动服务')
            admin.password_hash, admin.must_change_password, admin.enabled = encoded, True, True
            admin.updated_at = datetime.now(UTC)
            db.execute(delete(LoginSession).where(LoginSession.account_id == admin.id))
            runs = db.scalars(select(Message).join(QASession).where(
                QASession.principal_id == admin.id, Message.run_state.in_(ACTIVE)).with_for_update(of=Message)).all()
            for run in runs:
                cancel(run, db, 'password_reset', '密码已重置，请重新登录后提问。')
        print('管理员密码已重置；旧登录已撤销，下次登录必须改密。')
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
