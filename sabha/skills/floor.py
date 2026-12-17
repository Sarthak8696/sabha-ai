"""Let the facilitator invite a teammate to speak when someone asks them a question."""

from sabha.agent import STRING, Tool, schema


class Floor:
    def __init__(self, room):
        self.room = room

    def tools(self):
        return [Tool("give_floor", "Invite a teammate to answer when someone asks them a question directly. "
                     "Name the teammate, then say nothing so they can speak for themselves.",
                     schema({"name": STRING}, "name"), self.give_floor)]

    def give_floor(self, context, name):
        participants, _ = self.room.details()
        present = self.room.present_ids()
        for person in participants:
            if (person.get("kind") == "teammate" and person["id"] in present
                    and person["name"].casefold() == name.strip().casefold()):
                self.room.set_floor(person["id"])
                return {"floor": person["name"]}
        return {"error": f"There is no teammate named {name} present to give the floor to."}
