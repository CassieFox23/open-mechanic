# Security Policy

## Reporting a vulnerability

Please report security problems privately through GitHub's private vulnerability reporting: open this repository's **Security** tab and choose **Report a vulnerability**. Please don't open a public issue for a security problem.

## Scope

open-mechanic reads data from a car's OBD-II port and, for an AI diagnosis, sends fault codes, sensor readings and the vehicle details you supply to the Anthropic API. Reports about API key handling, the local SQLite database and JSON session logs, the read-only HTTP API, or any path that could write to a vehicle are especially welcome.

## Supported versions

Only the latest commit on the default branch is supported.
