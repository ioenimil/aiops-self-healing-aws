"""Architecture diagrams for aiops-self-healing-aws, generated with the
`diagrams` library (Graphviz).

Requires the Graphviz `dot` binary on PATH and `pip install -r
docs/diagrams/requirements.txt`. Run: python docs/diagrams/generate_diagrams.py

Regenerate after any change to infra/modules/** that alters the topology or
the alarm -> EventBridge -> {remediation, analysis} flow.
"""

from diagrams import Cluster, Diagram, Edge, Node
from diagrams.aws.compute import EC2AutoScaling, EC2Instance, Lambda
from diagrams.aws.integration import EventbridgeRule
from diagrams.aws.management import (
    AmazonDevopsGuru,
    Cloudwatch,
    CloudwatchAlarm,
    CloudwatchLogs,
    SystemsManagerAutomation,
)
from diagrams.aws.ml import Bedrock
from diagrams.aws.network import ALB, InternetGateway
from diagrams.aws.database import Dynamodb
from diagrams.onprem.client import Client
from diagrams.onprem.monitoring import Grafana
from diagrams.saas.chat import Slack

GRAPH_ATTR = {
    "fontname": "Helvetica-Bold",
    "fontsize": "24",
    "bgcolor": "white",
    "pad": "0.6",
    "splines": "ortho",
    "nodesep": "0.9",
    "ranksep": "1.1",
    "outputorder": "edgesfirst",
}
NODE_ATTR = {"fontname": "Helvetica", "fontsize": "12"}
EDGE_ATTR = {"fontname": "Helvetica", "fontsize": "11"}

BLUE = "#3B6EC2"
LIGHT_BLUE = "#EEF3FC"
STEEL = "#5B7FBD"
GREEN = "#3E9B5C"
LIGHT_GREEN = "#EAF7EE"
AMBER = "#C77700"
LIGHT_AMBER = "#FFF4E0"
PURPLE = "#7B4FC0"
LIGHT_PURPLE = "#F1EAFB"
RED = "#C0392B"
LIGHT_RED = "#FDECEA"
GRAY = "#6B6B6B"


def diagram_1_platform_observability():
    with Diagram(
        "Platform & Observability — Always-On Topology",
        filename="docs/diagrams/01-platform-observability",
        show=False,
        direction="LR",
        graph_attr=GRAPH_ATTR,
        node_attr=NODE_ATTR,
        edge_attr=EDGE_ATTR,
    ):
        k6 = Client("k6 Load Generator\n(operator machine)")

        with Cluster(
            "VPC — 10.0.0.0/16 (eu-west-1)",
            graph_attr={"bgcolor": LIGHT_BLUE, "pencolor": STEEL, "style": "rounded", "fontname": "Helvetica-Bold", "margin": "28"},
        ):
            igw = InternetGateway("Internet Gateway")

            with Cluster(
                "Public Subnets (2 AZs)",
                graph_attr={"bgcolor": "#FFFFFF", "pencolor": "#B8C6E6", "style": "rounded", "fontname": "Helvetica-Bold", "margin": "28"},
            ):
                alb = ALB("Application Load Balancer\nHTTP :80 -> target group")

                with Cluster(
                    "Auto Scaling Group\ndesired=1, max=2",
                    graph_attr={"bgcolor": LIGHT_AMBER, "pencolor": AMBER, "style": "rounded", "fontname": "Helvetica-Bold", "margin": "28", "labelloc": "b"},
                ):
                    app = EC2Instance("App EC2 (t3.micro)\nFastAPI + Docker\n(systemd) + /chaos/*")

                grafana = Grafana("Grafana OSS (EC2)\nfile-provisioned\nCloudWatch datasource")

        with Cluster(
            "AWS Managed Observability & AI Services",
            graph_attr={"bgcolor": LIGHT_GREEN, "pencolor": GREEN, "style": "rounded", "fontname": "Helvetica-Bold", "margin": "28"},
        ):
            cw = Cloudwatch("CloudWatch\nmetrics . logs . alarms")
            guru = AmazonDevopsGuru("DevOps Guru\n(tag-scoped\nresource collection)")

        k6 >> Edge(color=STEEL, label="steady HTTP load") >> igw
        igw >> Edge(color=STEEL) >> alb
        alb >> Edge(color=AMBER, label="forward :8000") >> app
        alb >> Edge(color=GREEN, style="dashed", label="target-level metrics\n(source of truth)", constraint="false") >> cw
        app >> Edge(color=GREEN, style="dashed", label="structured JSON logs\n+ CW Agent (mem %)") >> cw
        cw >> Edge(color=GREEN, style="dotted", label="dashboards pull metrics", constraint="false") >> grafana
        guru >> Edge(color=GREEN, style="dashed", label="anomaly detection\n(tag scope only)", constraint="false") >> app


def diagram_2_self_healing_ai_flow():
    with Diagram(
        "Guarded Self-Healing & AI Analysis Flow — Event-Driven Pipeline",
        filename="docs/diagrams/02-self-healing-ai-analysis-flow",
        show=False,
        direction="TB",
        graph_attr=GRAPH_ATTR,
        node_attr=NODE_ATTR,
        edge_attr=EDGE_ATTR,
    ):
        with Cluster(
            "Fault Injection (feature 002)",
            graph_attr={"bgcolor": LIGHT_RED, "pencolor": RED, "style": "rounded", "fontname": "Helvetica-Bold", "margin": "28"},
        ):
            chaos = Node(
                "Chaos Experiments\nFIS templates +\n/chaos/* endpoints",
                shape="box",
                style="rounded,filled",
                fillcolor="white",
                color=RED,
                fontname="Helvetica",
                fontsize="12",
                width="2.6",
                height="1.3",
                fixedsize="true",
            )

        alarm = CloudwatchAlarm("CloudWatch Alarms\n5xx-rate (rate-based, M-of-N)\nASG CPU >=80% (5-min, M-of-N)")
        rule = EventbridgeRule("Alarm State-Change Rule\n(EventBridge, 2 targets)")

        with Cluster(
            "Guarded Remediation Ladder",
            graph_attr={"bgcolor": LIGHT_AMBER, "pencolor": AMBER, "style": "rounded", "fontname": "Helvetica-Bold", "margin": "28"},
        ):
            selfheal = Lambda(
                "selfheal Lambda (decision brain)\nkill-switch + cooldown guarded\n"
                "error-rate: restart -> scale-out -> page\n"
                "saturation: scale-out -> page"
            )
            runbooks = SystemsManagerAutomation("SSM Automation\nrestart-app /\nset-asg-capacity")
            target_asg = EC2AutoScaling("App ASG\n(runbook target;\nguarded scale-in after recovery)")

            selfheal >> Edge(color=AMBER, label="guarded execution") >> runbooks
            runbooks >> Edge(color=AMBER, label="restart / scale") >> target_asg

        with Cluster(
            "AI Analysis Sidecar",
            graph_attr={"bgcolor": LIGHT_PURPLE, "pencolor": PURPLE, "style": "rounded", "fontname": "Helvetica-Bold", "margin": "28"},
        ):
            analysis = Lambda("analysis Lambda\nchecks /selfheal/analysis-enabled\n(fail-open, parallel consumer)")
            logs = CloudwatchLogs("App Logs\nLogs Insights\n(~50 error lines)")
            asg_activity = EC2AutoScaling("ASG Activities\n(DescribeScalingActivities)")
            bedrock = Bedrock("Amazon Nova Lite\n(Bedrock Converse API)")

            analysis >> Edge(color=PURPLE, label="gather") >> logs
            analysis >> Edge(color=PURPLE, label="gather") >> asg_activity
            [logs, asg_activity] >> Edge(color=PURPLE, label="grounded prompt") >> bedrock
            bedrock >> Edge(color=PURPLE, style="dashed", label="root-cause JSON") >> analysis

        incidents = Dynamodb("Incidents Table\ncooldown + audit +\nai_analysis enrichment")
        slack = Slack("Slack Channel\n(incoming webhook)")

        chaos >> Edge(color=RED, label="triggers") >> alarm
        alarm >> Edge(color=GRAY) >> rule
        rule >> Edge(color=AMBER, label="target 1") >> selfheal
        rule >> Edge(color=PURPLE, label="target 2 (parallel,\nnever delays target 1)") >> analysis

        selfheal >> Edge(color=AMBER, label="audit write:\nattempts[], escalation") >> incidents
        selfheal >> Edge(color=AMBER, label="timeline +\n<!channel> page") >> slack
        analysis >> Edge(color=PURPLE, label="ai_analysis\nenrichment") >> incidents
        analysis >> Edge(color=PURPLE, label="follow-up:\nAI analysis") >> slack


if __name__ == "__main__":
    diagram_1_platform_observability()
    diagram_2_self_healing_ai_flow()
    print("Wrote docs/diagrams/01-platform-observability.png")
    print("Wrote docs/diagrams/02-self-healing-ai-analysis-flow.png")
