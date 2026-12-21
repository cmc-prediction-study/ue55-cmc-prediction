#pragma once

#include "CoreMinimal.h"

struct FCmcInputSample
{
	double TimeS = 0.0;
	float MoveFwd = 0.f;
	float MoveRight = 0.f;
	float YawDeg = 0.f;
};

/** 입력 파일 한 개. 형식은 docs/data_schema.md. */
class FCmcInputSequence
{
public:
	bool Load(const FString& Path, FString& OutError);
	bool Save(const FString& Path, const FString& RunId) const;

	/** Cursor부터 앞으로 가며 TimeS 이하인 마지막 행을 돌려준다. 값 사이는 직전 값 유지다. */
	int32 Advance(int32 Cursor, double TimeS) const;

	void Reset() { Samples.Reset(); }
	void Reserve(int32 Rows) { Samples.Reserve(Rows); }
	void Add(const FCmcInputSample& Sample) { Samples.Add(Sample); }
	bool IsEmpty() const { return Samples.IsEmpty(); }
	int32 Num() const { return Samples.Num(); }
	double DurationS() const { return Samples.IsEmpty() ? 0.0 : Samples.Last().TimeS; }
	const FCmcInputSample& operator[](int32 Index) const { return Samples[Index]; }

private:
	TArray<FCmcInputSample> Samples;
};
