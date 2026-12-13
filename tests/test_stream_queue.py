from contextlib import contextmanager
import threading
import pytest
from vanta_backend.ingest import stream


@pytest.mark.parametrize("parallel",[False,True])
def test_proxy_queue_bounded_and_cleanup(tmp_path,monkeypatch,parallel):
    st=object.__new__(stream.Stream)
    st.root,st.limit,st.settings,st.cancel,st.pending_proxy=tmp_path,256*2**20,{},threading.Event(),None
    started,active,seen=threading.Event(),set(),[]
    @contextmanager
    def load(group,*args,**kwargs):
        active.add(group)
        seen.append(group)
        if group==2:
            started.set()
        try:
            yield group
        finally:
            active.remove(group)
    monkeypatch.setattr(st,"materialize",load)
    monkeypatch.setattr(stream,"_prefetch_allowed",lambda *a:parallel)
    with pytest.raises(ValueError,match="cancel"):
        with st.proxy_queue() as take:
            with take(1,2,.1,"") as one:
                assert one==1 and started.wait(.5)==parallel
                assert len(active)==1+int(parallel)
            with take(2,3,.2,"") as two:
                assert two==2
                raise ValueError("cancel")
    assert not active and seen[:2]==[1,2] and len(seen)<=3


def test_background_profiles_do_not_prefetch(tmp_path):
    for mode in ("eco","background"):
        assert not stream._prefetch_allowed(mode,2**30,tmp_path,True)
    assert not stream._prefetch_allowed("max",2**30,tmp_path,False)
