#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void pose_err_fun(double *nom_x, double *delta_x, double *out_34632260927392238);
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_3570904010174090475);
void pose_H_mod_fun(double *state, double *out_985563114334966941);
void pose_f_fun(double *state, double dt, double *out_9124001860830107940);
void pose_F_fun(double *state, double dt, double *out_6891054009148457470);
void pose_h_4(double *state, double *unused, double *out_536478882850029819);
void pose_H_4(double *state, double *unused, double *out_1739724116389679548);
void pose_h_10(double *state, double *unused, double *out_547798168329241660);
void pose_H_10(double *state, double *unused, double *out_5023530541996552894);
void pose_h_13(double *state, double *unused, double *out_5808798462108096335);
void pose_H_13(double *state, double *unused, double *out_2094031346912844476);
void pose_h_14(double *state, double *unused, double *out_3884369105404373820);
void pose_H_14(double *state, double *unused, double *out_1343064315905692748);
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt);
}