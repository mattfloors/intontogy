from rdflib import Namespace, URIRef

# Base for opaque, UUID-based identifiers. Replaced per installation via config.
BASE = "https://easy.example/id/"

SH = Namespace("http://www.w3.org/ns/shacl#")
EASY = Namespace("https://easy.example/ns/")  # meta-model annotations (e.g. locked core)

# Named graphs
G_PUBLISHED = URIRef("urn:graph:ontology:published")
G_DRAFT = URIRef("urn:graph:ontology:draft")


G_HISTORY = URIRef("urn:graph:ontology:history")  # one record per published version
VERSION_PREFIX = "urn:graph:ontology:version:"  # full copy of the ontology as published


def version_graph(number: int) -> URIRef:
    return URIRef(f"{VERSION_PREFIX}{number}")


SITE_PREFIX = "urn:graph:site:"


def site_graph(site_id: str) -> URIRef:
    return URIRef(f"{SITE_PREFIX}{site_id}")


AUDIT_PREFIX = "urn:graph:audit:"  # must not start with SITE_PREFIX: it holds no instance data


def audit_graph(site_id: str) -> URIRef:
    return URIRef(f"{AUDIT_PREFIX}{site_id}")


def new_uri(uuid_str: str) -> URIRef:
    return URIRef(f"{BASE}{uuid_str}")
