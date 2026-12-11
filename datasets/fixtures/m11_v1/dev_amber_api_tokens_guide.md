# Amber Ledger API Authentication Tokens & Backoff Guide

## Section 1: Webhook Retry Policy
Signed webhook deliveries use exponential backoff capping at 120 seconds between attempts.
Pagination cursors expire 30 minutes after issuance on read endpoints.

## Section 2: Security Contacts
Token rotation procedures reference the internal platform ticket queue without printing hardware token serials or client secret vault paths.
