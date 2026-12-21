"""Issue or revoke a virtual key using the operator's DynamoDB permissions."""
import argparse
import os
import re
import boto3
from gateway.cloud import dynamo_options
from gateway.auth.key_management import generate_virtual_key, lookup_id
from gateway.auth.rbac import Role


def issue(table, team, role):
    token = generate_virtual_key()
    identifier = lookup_id(token)
    table.put_item(Item={
        "PK": "KEY#" + identifier, "SK": "METADATA", "key_id": identifier,
        "team_id": team, "role": role.value, "status": "active",
        "GSI1PK": team, "GSI1SK": "METADATA",
    }, ConditionExpression="attribute_not_exists(PK)")
    return token


def revoke(table, team, identifier):
    if not re.fullmatch(r"v1-[0-9a-f]{64}", identifier):
        raise ValueError("Expected a v1 lookup identifier")
    table.update_item(Key={"PK": "KEY#" + identifier, "SK": "METADATA"},
                      UpdateExpression="SET #status = :revoked, is_active = :off",
                      ConditionExpression="team_id = :team",
                      ExpressionAttributeNames={"#status": "status"},
                      ExpressionAttributeValues={":revoked": "revoked", ":off": False, ":team": team})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("issue")
    create.add_argument("team")
    create.add_argument("role", choices=[r.value for r in Role])
    remove = commands.add_parser("revoke")
    remove.add_argument("team")
    remove.add_argument("identifier")
    args = parser.parse_args()
    table = boto3.resource("dynamodb", **dynamo_options()).Table(
        os.environ.get("DYNAMODB_TABLE", "aperture_data"))
    if args.command == "issue":
        token = issue(table, args.team, Role(args.role))
        print(lookup_id(token), token)
    else:
        revoke(table, args.team, args.identifier)


if __name__ == "__main__":
    main()
