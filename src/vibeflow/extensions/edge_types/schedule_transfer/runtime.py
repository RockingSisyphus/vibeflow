"""Runtime decision for the schedule_transfer edge."""

def decide(edge):
    return {"trigger": True, "outputs": edge.available}
