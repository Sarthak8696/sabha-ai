"""An in-memory view of recorded people and their reporting relationships."""

from collections import defaultdict


class ReportingGraph:
    def __init__(self, people):
        self.people = {person["id"]: person for person in people}
        self.reports = defaultdict(list)
        for person in self.people.values():
            if person["manager_id"] in self.people:
                self.reports[person["manager_id"]].append(person)

    def direct_reports(self, person_id):
        return self.reports.get(person_id, ())

    def management_chain(self, person_id):
        chain = []
        seen = {person_id}
        manager_id = self.people[person_id]["manager_id"]
        while manager_id in self.people and manager_id not in seen:
            manager = self.people[manager_id]
            chain.append(manager)
            seen.add(manager_id)
            manager_id = manager["manager_id"]
        return chain

    def peers(self, person_id):
        manager_id = self.people[person_id]["manager_id"]
        return [person for person in self.direct_reports(manager_id) if person["id"] != person_id]
