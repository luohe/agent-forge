"""Agent Session Management application layer.

Contracts, domain errors, ports and the use-case facade for the Session Catalog
and Session Group feature. Adapters (SQLAlchemy repositories, Node delete
client, run-status projection) implement the ports and are composed by
``services.agent_session_management_composition``.
"""
