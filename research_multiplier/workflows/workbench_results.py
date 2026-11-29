"""Project recorded Agent deliveries and their exact relationships without reading artifacts."""

from .workbench_agent_work import read_task_rows


def _review_receipt(task):
    review = task.get("review")
    attempt = task["attempt"]
    if (review and review.get("generation") == attempt.get("generation") == task["generation"]
            and review.get("delivery_sha256") == attempt["result_sha256"]):
        return {key: review[key] for key in ("id", "delivery_sha256", "decision", "reviewed_at")}
    return None


def _result(task, deliveries):
    spec = task["spec"]
    attempt = task["attempt"]
    status, reason = "unplaced", "claim_binding_unavailable"
    predecessor = None
    if spec["mode"] == "review":
        previous = deliveries.get(spec.get("predecessor_id"))
        if previous and previous["attempt"]["result_sha256"] == spec.get("predecessor_sha256"):
            status, reason = "supporting", "review_of_delivery"
            predecessor = {
                "task_id": previous["id"], "generation": previous["generation"],
                "delivery_sha256": previous["attempt"]["result_sha256"],
            }
        else:
            reason = "predecessor_unavailable"
    return {
        "task_id": task["id"], "generation": task["generation"], "title": spec["title"], "mode": spec["mode"],
        "agent_id": spec["agent_id"], "agent_name": spec.get("agent_name") or spec["name"],
        "delivery_sha256": attempt["result_sha256"], "delivered_at": attempt["finished_at"], "status": task["state"],
        "review": _review_receipt(task), "placement": {"status": status, "reason": reason}, "predecessor": predecessor,
    }


def list_results(store):
    tasks = read_task_rows(store)
    deliveries = {task["id"]: task for task in tasks or [] if (task["attempt"] or {}).get("result_sha256")}
    counts = {"unplaced": 0, "supporting": 0}
    items = []
    for task in deliveries.values():
        item = _result(task, deliveries)
        counts[item["placement"]["status"]] += 1
        items.append(item)
    return {"available": tasks is not None, "items": items, "counts": counts}
