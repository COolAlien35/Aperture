"""Create and verify only Aperture's two staging MSK topics."""

import argparse
import asyncio
import re

from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.admin.config_resource import ConfigResource
from aiokafka.errors import TopicAlreadyExistsError
import boto3

from consumer.kafka import connection_options
from gateway.cloud import region, staging
from scripts.staging_contract import require

TOPICS = {
    "aperture.usage-events": ("604800000", "CreateTime"),
    "aperture.usage-events.dlq": ("1209600000", "LogAppendTime"),
}


async def provision(admin):
    await admin.start()
    try:
        existing = set(await admin.list_topics())
        for name, (retention, timestamp) in TOPICS.items():
            configs = {
                "retention.ms": retention,
                "message.timestamp.type": timestamp,
                "min.insync.replicas": "2",
                "cleanup.policy": "delete",
            }
            if name not in existing:
                response = await admin.create_topics(
                    [NewTopic(name, 3, 2, topic_configs=configs)]
                )
                rows = response.topic_errors
                require(
                    len(rows) == 1
                    and rows[0][0] == name
                    and rows[0][1] in (0, TopicAlreadyExistsError.errno),
                    "Kafka refused topic creation",
                )
            metadata = await admin.describe_topics([name])
            require(
                len(metadata) == 1 and metadata[0]["error_code"] == 0,
                "cannot describe staging topic",
            )
            partitions = metadata[0]["partitions"]
            require(
                len(partitions) == 3
                and all(
                    row["error_code"] == 0
                    and len(row["replicas"]) == len(row["isr"]) == 2
                    and set(row["replicas"]) == set(row["isr"])
                    and row["leader"] in row["isr"]
                    for row in partitions
                ),
                "staging topic does not have three healthy replicated partitions",
            )
            resources = await admin.describe_configs(
                [ConfigResource("TOPIC", name, configs)]
            )
            require(
                len(resources) == 1 and len(resources[0].resources) == 1,
                "missing topic configuration",
            )
            code, _, resource_type, resource_name, config_rows = resources[0].resources[
                0
            ]
            actual = {row[0]: row[1] for row in config_rows}
            require(
                code == 0
                and resource_type == 2
                and resource_name == name
                and actual == configs,
                "staging topic settings differ from Terraform specification",
            )
    finally:
        await admin.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cluster_arn")
    args = parser.parse_args()
    try:
        require(staging(), "use the private staging topic operator")
        aws_region = region()
        session = boto3.Session(region_name=aws_region)
        account = session.client("sts").get_caller_identity()["Account"]
        require(
            re.fullmatch(
                rf"arn:aws:kafka:{aws_region}:{account}:cluster/aperture-staging/[a-f0-9-]+-[0-9]+",
                args.cluster_arn,
            ),
            "wrong staging MSK cluster",
        )
        broker = session.client("kafka").get_bootstrap_brokers(
            ClusterArn=args.cluster_arn
        )["BootstrapBrokerStringSaslIam"]
        asyncio.run(provision(AIOKafkaAdminClient(**connection_options(broker))))
    except Exception:
        parser.exit(
            1,
            "Could not verify both staging topics. Check authorization, VPC reachability and broker state.\n",
        )
    print("Both staging Kafka topics match the reviewed specification")


if __name__ == "__main__":
    main()
