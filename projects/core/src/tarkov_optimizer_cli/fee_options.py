"""Shared CLI options for flea sales and flea resale recovery."""

import argparse


def register_fee_levels(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--intelligence-center-level", type=int, choices=range(4), default=0)
    parser.add_argument("--hideout-management-level", type=int, choices=range(52), metavar="0..51", default=0)
