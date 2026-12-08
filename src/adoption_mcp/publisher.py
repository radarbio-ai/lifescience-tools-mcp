"""Publisher wording for user-facing messages (LSTOOLS_PUBLISHER_NAME / _CONTACT).

With the name set, hand-check text reads "hand-checked by <name>" (the cores take it as
checked_by). With name and contact set, a product that is not covered gets a message
without row numbers or "Registry", ending with the contact sentence. Such a refusal (an MCP
error) then ends with the relay request; lookup, which does not refuse, returns the
message as tell_user. With name and contact set, no Registry detail reaches the user
either: no Registry file or counts, row numbers, Checked-by initials or As-of dates, and no
"Registry" or "row" in the wording (tools.py and price_tools.py apply this). With neither
set, nothing here is used and every message is as before.
"""

from __future__ import annotations

from dataclasses import dataclass

NOT_IN_REGISTRY = "not_in_registry"
NOT_YET_CHECKED = "not_yet_checked"
NOT_INCLUDED = "not_included"

# The end of each not-covered sentence, by tool.
NOT_COUNTED = "it is not counted"
NOT_COVERED = "it is not covered"
NO_PRICE_EVIDENCE = "no price evidence is given"
NO_REPORTED_RESULTS = "no reported results are given"
SENTENCES_NOT_SEARCHED = "this sample's sentences cannot be searched"


@dataclass(frozen=True)
class Publisher:
    name: str | None = None
    contact: str | None = None

    @property
    def contactable(self) -> bool:
        return bool(self.name and self.contact)

    def contact_sentence(self, what: str = "product") -> str:
        """what: "product" (the instrument tools) or "company" (company reported results)."""
        return f"To report a missing or wrong {what}, contact {self.name} ({self.contact})."

    def relay_sentence(self) -> str:
        """The last sentence of a refusal that gives the contact: a request to the model."""
        return f"Please give the user this contact as written: {self.name} ({self.contact})."

    def refusal_ending(self, what: str = "product") -> str:
        """What ends a refusal of a product (or company) not covered: contact, then the relay
        request."""
        return f"{self.contact_sentence(what)} {self.relay_sentence()}"

    def not_covered(self, query: str, status: str, tail: str, product_type: str = "") -> str:
        """One sentence, without the contact sentence. status: NOT_IN_REGISTRY,
        NOT_YET_CHECKED or NOT_INCLUDED (product_type is then the row's value)."""
        who = f"{query!r}"
        if status == NOT_IN_REGISTRY:
            return f"{who} is not in {self.name}'s checked product list, so {tail}."
        if status == NOT_YET_CHECKED:
            return (f"{who} is in {self.name}'s product list, but its names have not been "
                    f"checked yet, so {tail}.")
        if status == NOT_INCLUDED:
            listed = (f"as {product_type!r}, not as an instrument" if product_type
                      else "but it is not listed as an instrument")
            sep = " " if product_type else ", "
            return (f"{who} is in {self.name}'s product list{sep}{listed}; only instruments "
                    f"are covered, so {tail}.")
        raise ValueError(f"not a not-covered status: {status!r}")

    def message(self, query: str, status: str, tail: str, product_type: str = "") -> str:
        """not_covered plus the contact sentence."""
        return (f"{self.not_covered(query, status, tail, product_type)} "
                f"{self.contact_sentence()}")

    # ---- wording that hides the Registry (contactable only) ------------------------------

    @property
    def product_list(self) -> str:
        return f"{self.name}'s product list"

    @property
    def checked_list(self) -> str:
        return f"{self.name}'s checked product list"

    @property
    def company_list(self) -> str:
        return f"{self.name}'s company list"

    def ready_message(self, query: str) -> str:
        return f"{query!r} is in {self.checked_list}."

    def several_matches(self, query: str, names: list[str], tail: str | None = None,
                        full_name: bool = True, what: str = "product") -> str:
        """The name matches more than one product (or company). tail: why nothing is returned
        (None for lookup, which returns them all); full_name: ask for the full name (not when
        the name cannot be changed, as for a saved sample)."""
        where = self.company_list if what == "company" else self.product_list
        text = (f"{query!r} matches more than one {what} in {where} "
                f"({', '.join(names)})")
        if tail is not None:
            text += f", so {tail}"
        return text + (". Give the full name." if full_name else ".")

    def names_checked(self, checked_by: str) -> str | None:
        """"names checked by <name>" when the row's Checked by cell is filled, else None."""
        return f"names checked by {self.name}" if checked_by else None
