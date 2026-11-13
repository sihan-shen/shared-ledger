"""Interactive local account opening; never accepts a password on the command line."""

import getpass
import os

from app.storage.auth import AccountOpening, PostgresAuth


def main() -> None:
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("请先设置DATABASE_URL并完成结构初始化")
    account = input("名单中的账号：")
    name = input("显示名称：")
    owner = input("登记领用人：")
    channel = input("本人登记交付渠道：")
    password = getpass.getpass("初始临时密码（不回显）：")
    if password != getpass.getpass("再次输入临时密码："):
        raise SystemExit("两次密码不一致，未开通账号")
    user_id = PostgresAuth(dsn).provision_account(
        AccountOpening(
            account=account,
            display_name=name,
            owner_label=owner,
            delivery_channel=channel,
            temporary_password=password,
            operator=getpass.getuser(),
        )
    )
    print(f"账号已开通：{user_id}。请由维护人员通过登记本人渠道单独交付临时凭据。")


if __name__ == "__main__":
    main()
