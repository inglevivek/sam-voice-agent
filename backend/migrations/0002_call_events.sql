-- Alerts (red flags) and handoffs, for the staff screen.
CREATE TABLE call_events (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_id CHAR(32) NOT NULL,
    kind VARCHAR(20) NOT NULL CHECK (kind IN ('alert', 'handoff')),
    detail VARCHAR(200) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
