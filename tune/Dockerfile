# GKE 上の Ray ヘッド／ワーカーで使うイメージ。Ray 公式の CPU 版イメージに LightGBM とデータを追加する
FROM rayproject/ray:2.61.0-py312-cpu

# LightGBM が使う OpenMP ランタイム
RUN sudo apt-get update \
    && sudo apt-get install -y --no-install-recommends libgomp1 \
    && sudo rm -rf /var/lib/apt/lists/*

# ローカル（pyproject.toml）と同じバージョンにそろえる
RUN pip install --no-cache-dir lightgbm==4.7.0 scikit-learn==1.10.0

# Covertype をビルド時にダウンロードしてイメージに入れておく（実行時に外部へ取りに行かない）
ENV SCIKIT_LEARN_DATA=/home/ray/scikit_learn_data
RUN python -c "from sklearn.datasets import fetch_covtype; X, y = fetch_covtype(return_X_y=True); print(X.shape)"

COPY tune_lgbm.py /home/ray/app/tune_lgbm.py
WORKDIR /home/ray/app
