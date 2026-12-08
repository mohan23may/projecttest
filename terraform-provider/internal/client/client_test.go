package client

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestErrorEnvelopeAndValidationShape(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer tok" {
			t.Errorf("missing bearer token")
		}
		switch r.URL.Path {
		case "/v1/projects/missing":
			w.WriteHeader(404)
			w.Write([]byte(`{"error": {"code": "not_found", "message": "Project not found"}}`))
		case "/v1/endpoints":
			w.WriteHeader(422)
			w.Write([]byte(`{"detail": [{"loc": ["body", "name"], "msg": "bad"}]}`))
		default:
			w.WriteHeader(500)
			w.Write([]byte(`boom`))
		}
	}))
	defer srv.Close()
	c := New(srv.URL, "tok")
	err := c.Do(context.Background(), "GET", "/projects/missing", nil, nil, nil)
	if e, ok := err.(*APIError); !ok || e.Code != "not_found" || e.Message != "Project not found" || !IsNotFound(err) {
		t.Fatalf("got %#v", err)
	}
	err = c.Do(context.Background(), "POST", "/endpoints", nil, map[string]string{"name": "x"}, nil)
	if e, ok := err.(*APIError); !ok || e.Status != 422 || e.Code != "validation_error" {
		t.Fatalf("got %#v", err)
	}
	err = c.Do(context.Background(), "GET", "/other", nil, nil, nil)
	if e, ok := err.(*APIError); !ok || e.Status != 500 || e.Message != "boom" || IsNotFound(err) {
		t.Fatalf("got %#v", err)
	}
}

func TestListFollowsCursor(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		if r.URL.Query().Get("project_id") != "p1" {
			t.Errorf("project_id not passed")
		}
		var body any
		switch r.URL.Query().Get("cursor") {
		case "":
			body = map[string]any{"items": []map[string]string{{"id": "a"}, {"id": "b"}}, "next_cursor": "2"}
		case "2":
			body = map[string]any{"items": []map[string]string{{"id": "c"}}, "next_cursor": nil}
		}
		json.NewEncoder(w).Encode(body)
	}))
	defer srv.Close()
	items, err := List[APIKey](context.Background(), New(srv.URL, ""), "/api-keys", ProjectQuery("p1"))
	if err != nil || len(items) != 3 || items[2].ID != "c" || calls != 2 {
		t.Fatalf("items=%v err=%v calls=%d", items, err, calls)
	}
}

func TestListAcceptsBareArray(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`[{"id": "p1", "name": "demo"}]`))
	}))
	defer srv.Close()
	items, err := List[Project](context.Background(), New(srv.URL, ""), "/projects", nil)
	if err != nil || len(items) != 1 || items[0].Name != "demo" {
		t.Fatalf("items=%v err=%v", items, err)
	}
}

func TestPollTimesOut(t *testing.T) {
	c := New("http://unused", "")
	c.PollInterval = time.Millisecond
	n := 0
	if err := c.Poll(context.Background(), time.Second, func() (bool, error) { n++; return n == 3, nil }); err != nil || n != 3 {
		t.Fatalf("err=%v n=%d", err, n)
	}
	if err := c.Poll(context.Background(), 5*time.Millisecond, func() (bool, error) { return false, nil }); err == nil {
		t.Fatal("expected a timeout")
	}
}
