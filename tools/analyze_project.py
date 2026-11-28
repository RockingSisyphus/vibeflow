#!/usr/bin/env python3
"""Run the on-demand project analysis tool."""

if __package__:
    from .project_analysis.analyzer import main
else:
    from project_analysis.analyzer import main


if __name__ == "__main__":
    main()
